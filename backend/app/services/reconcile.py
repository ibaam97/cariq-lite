"""Stage 9: settle pending Knowledge Base ingestion without a user polling.

Bedrock ingestion is asynchronous and can stall or fail. The API normally learns
a document's status when the user's page polls it; this loop does the same for
every pending document so status never depends on a browser being open, and it
retries a failed ingestion once (bounded).

Why in-process rather than EventBridge/Lambda: it reuses the existing status
code, needs no new infrastructure or IAM, and the ingestion volume is tiny. A
Postgres advisory lock keeps it to one runner when several API tasks are up.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.logging import log_event
from app.models.document import Document
from app.services import kb

logger = logging.getLogger(__name__)
MAX_INGESTION_RETRIES = 1
# Arbitrary constant identifying this job's advisory lock.
RECONCILE_LOCK_ID = 74_219_009


async def _try_lock(db: AsyncSession) -> bool:
    if db.bind is None or db.bind.dialect.name != "postgresql":
        return True  # SQLite in tests: single process, nothing to coordinate.
    result = await db.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": RECONCILE_LOCK_ID})
    return bool(result.scalar())


async def _unlock(db: AsyncSession) -> None:
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        await db.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": RECONCILE_LOCK_ID})


async def reconcile_pending_documents(
    session_factory: async_sessionmaker[AsyncSession] | Callable[[], Any],
) -> dict[str, int]:
    """One pass over all pending documents. Returns counts for logging/tests.

    This is a system job, so it is deliberately NOT user-scoped: it reads every
    pending document across users and only ever writes ingestion status fields.
    """
    counts = {"checked": 0, "ready": 0, "failed": 0, "retried": 0, "skipped_locked": 0}
    bucket = get_settings().s3_uploads_bucket
    if not bucket:
        return counts

    async with session_factory() as db:
        if not await _try_lock(db):
            counts["skipped_locked"] = 1
            return counts
        try:
            result = await db.execute(
                select(Document).where(Document.status == "pending").order_by(Document.created_at)
            )
            for document in result.scalars().all():
                counts["checked"] += 1
                try:
                    if document.ingestion_job_id is None:
                        document.ingestion_job_id = await asyncio.to_thread(kb.start_ingestion)
                        await db.commit()
                        if document.ingestion_job_id is None:
                            continue  # another sync is running; try next pass
                    new_status, reason = await asyncio.to_thread(
                        kb.get_document_status,
                        f"s3://{bucket}/{document.s3_key}",
                        document.ingestion_job_id,
                    )
                except (BotoCoreError, ClientError):
                    logger.exception(
                        "Reconciliation could not check document (document_id=%s)", document.id
                    )
                    continue

                if new_status == "ready":
                    document.status = "ready"
                    document.error = None
                    counts["ready"] += 1
                elif new_status == "failed":
                    if document.ingestion_retries < MAX_INGESTION_RETRIES:
                        document.ingestion_retries += 1
                        try:
                            document.ingestion_job_id = await asyncio.to_thread(
                                kb.start_ingestion
                            )
                        except (BotoCoreError, ClientError):
                            logger.exception(
                                "Reconciliation retry failed to start (document_id=%s)",
                                document.id,
                            )
                            document.ingestion_job_id = None
                        counts["retried"] += 1
                    else:
                        document.status = "failed"
                        document.error = reason
                        counts["failed"] += 1
                await db.commit()
        finally:
            await _unlock(db)

    log_event(logger, "reconcile_run", **counts)
    return counts


async def reconcile_forever(
    session_factory: async_sessionmaker[AsyncSession], interval_seconds: int
) -> None:
    while True:
        try:
            await reconcile_pending_documents(session_factory)
        except Exception:  # never let the background loop die
            logger.exception("Reconciliation pass failed")
        await asyncio.sleep(interval_seconds)
