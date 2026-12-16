import asyncio
import hashlib
import json
from datetime import datetime, timezone
import logging
from io import BytesIO
from uuid import UUID, uuid4

from botocore.exceptions import ClientError
from fastapi import HTTPException, UploadFile, status
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.logging import log_event
from app.models.document import Document
from app.services import kb, storage
from app.services.cars import get_car_or_404

logger = logging.getLogger(__name__)
MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_DOCUMENTS_PER_CAR = 3
FAILED_UPLOAD_REASON = "Document upload or Knowledge Base ingestion failed."
AWS_FAILURE_DETAIL = "Document storage or Knowledge Base service is unavailable."
SCANNED_PDF_DETAIL = "PDF has no text layer (scanned?). OCR is not supported."
REPLACE_PENDING_DETAIL = "This manual is still processing; replace it once it is ready."
ACTIVE_STATUSES = ("pending", "ready")


def content_sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


async def validate_pdf_upload(file: UploadFile) -> bytes:
    content = await file.read(MAX_PDF_BYTES + 1)
    if len(content) > MAX_PDF_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="PDF must be 25 MB or smaller.",
        )
    if (file.content_type or "").lower() != "application/pdf":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A PDF file is required.",
        )
    if not content.startswith(b"%PDF-"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A valid PDF file is required.",
        )

    try:
        reader = PdfReader(BytesIO(content), strict=False)
        text_length = sum(
            len((page.extract_text() or "").strip()) for page in reader.pages[:5]
        )
    except (PdfReadError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A valid PDF file is required.",
        ) from None

    if text_length < 200:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=SCANNED_PDF_DETAIL,
        )
    return content


async def list_documents(
    db: AsyncSession, user_id: UUID, car_id: UUID
) -> list[Document]:
    result = await db.execute(
        select(Document)
        .where(Document.user_id == user_id, Document.car_id == car_id)
        .order_by(Document.created_at, Document.id)
    )
    return list(result.scalars().all())


async def list_ready_documents(
    db: AsyncSession, user_id: UUID, car_id: UUID
) -> list[Document]:
    result = await db.execute(
        select(Document)
        .where(
            Document.user_id == user_id,
            Document.car_id == car_id,
            Document.status == "ready",
        )
        .order_by(Document.created_at, Document.id)
    )
    return list(result.scalars().all())


async def get_document_or_404(
    db: AsyncSession, user_id: UUID, car_id: UUID, document_id: UUID
) -> Document:
    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user_id,
            Document.car_id == car_id,
        )
    )
    document = result.scalar_one_or_none()
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Document not found"
        )
    return document


def _aws_configuration() -> tuple[str, str, str]:
    settings = get_settings()
    if not (
        settings.s3_uploads_bucket
        and settings.kb_id
        and settings.kb_data_source_id
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Document storage is not configured.",
        )
    return settings.s3_uploads_bucket, settings.kb_id, settings.kb_data_source_id


async def _mark_upload_failed(db: AsyncSession, document: Document) -> None:
    document.status = "failed"
    document.error = FAILED_UPLOAD_REASON
    await db.commit()


async def _cleanup_objects(bucket: str, keys: list[str], document_id: UUID) -> None:
    for key in keys:
        try:
            await asyncio.to_thread(storage.delete_object, bucket, key)
        except ClientError:
            logger.exception(
                "Could not clean up S3 object after upload failure (document_id=%s)",
                document_id,
            )


async def _find_same_content(
    db: AsyncSession, user_id: UUID, car_id: UUID, digest: str
) -> Document | None:
    result = await db.execute(
        select(Document)
        .where(
            Document.user_id == user_id,
            Document.car_id == car_id,
            Document.content_sha256 == digest,
            Document.status.in_(ACTIVE_STATUSES),
        )
        .order_by(Document.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


def _metadata_key(s3_key: str) -> str:
    return f"{s3_key}.metadata.json"


async def _create_and_ingest(
    db: AsyncSession,
    user_id: UUID,
    car_id: UUID,
    filename: str,
    content: bytes,
    digest: str,
    *,
    supersedes: Document | None = None,
) -> Document:
    """Store a new manual, optionally superseding an old one, and start ONE sync.

    A single ingestion job covers both the new object and the removal of the
    superseded one, because the KB sync mirrors the S3 data source.
    """
    bucket, _, _ = _aws_configuration()
    document = Document(
        id=uuid4(),
        user_id=user_id,
        car_id=car_id,
        s3_key="",
        filename=filename[:255] or "manual.pdf",
        content_sha256=digest,
    )
    document_id = document.id
    document.s3_key = f"manuals/{user_id}/{car_id}/{document_id}.pdf"
    db.add(document)
    await db.commit()
    await db.refresh(document)

    metadata_key = _metadata_key(document.s3_key)
    metadata = json.dumps(
        {
            "metadataAttributes": {
                "car_id": str(car_id),
                "user_id": str(user_id),
                "document_id": str(document_id),
            }
        },
        separators=(",", ":"),
    ).encode("utf-8")
    uploaded_keys = [document.s3_key, metadata_key]

    try:
        await asyncio.to_thread(
            storage.put_object, bucket, document.s3_key, content, "application/pdf"
        )
        await asyncio.to_thread(
            storage.put_object, bucket, metadata_key, metadata, "application/json"
        )
    except ClientError:
        logger.exception("Document upload failed (document_id=%s)", document_id)
        await _mark_upload_failed(db, document)
        await _cleanup_objects(bucket, uploaded_keys, document_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=AWS_FAILURE_DETAIL,
        ) from None

    if supersedes is not None:
        # The old manual stops being retrievable immediately (retrieval only
        # uses `ready` documents); its objects are removed so the next sync
        # deletes its vectors. A failed delete is logged, never fatal.
        supersedes.status = "superseded"
        supersedes.superseded_at = datetime.now(timezone.utc)
        await db.commit()
        await _cleanup_objects(
            bucket,
            [supersedes.s3_key, _metadata_key(supersedes.s3_key)],
            supersedes.id,
        )
        log_event(
            logger,
            "document_superseded",
            document_id=str(supersedes.id),
            replaced_by=str(document_id),
        )

    try:
        ingestion_job_id = await asyncio.to_thread(kb.start_ingestion)
    except ClientError:
        logger.exception("Knowledge Base ingestion failed to start (document_id=%s)", document_id)
        if supersedes is None:
            await _mark_upload_failed(db, document)
            await _cleanup_objects(bucket, uploaded_keys, document_id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=AWS_FAILURE_DETAIL,
            ) from None
        # The old manual is already gone; keep the new one pending so the
        # status poll or reconciliation loop starts ingestion later.
        ingestion_job_id = None

    document.ingestion_job_id = ingestion_job_id
    await db.commit()
    await db.refresh(document)
    return document


async def upload_document(
    db: AsyncSession,
    user_id: UUID,
    car_id: UUID,
    filename: str,
    content: bytes,
) -> tuple[Document, bool]:
    """Returns (document, created). Same content for the same car is not re-ingested."""
    _aws_configuration()
    await get_car_or_404(db, user_id, car_id)

    digest = content_sha256(content)
    existing = await _find_same_content(db, user_id, car_id, digest)
    if existing is not None:
        log_event(logger, "document_dedup_skip", document_id=str(existing.id))
        return existing, False

    count_result = await db.execute(
        select(func.count(Document.id)).where(
            Document.user_id == user_id,
            Document.car_id == car_id,
            Document.status.in_(ACTIVE_STATUSES),
        )
    )
    if count_result.scalar_one() >= MAX_DOCUMENTS_PER_CAR:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A car can have at most 3 pending or ready documents.",
        )

    document = await _create_and_ingest(db, user_id, car_id, filename, content, digest)
    return document, True


async def replace_document(
    db: AsyncSession,
    user_id: UUID,
    car_id: UUID,
    document_id: UUID,
    filename: str,
    content: bytes,
) -> tuple[Document, bool]:
    """Replace a ready manual with a new version. Returns (document, created)."""
    _aws_configuration()
    old = await get_document_or_404(db, user_id, car_id, document_id)
    digest = content_sha256(content)

    if old.status in ACTIVE_STATUSES and old.content_sha256 == digest:
        log_event(logger, "document_dedup_skip", document_id=str(old.id))
        return old, False
    if old.status == "pending":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=REPLACE_PENDING_DETAIL)
    if old.status == "superseded":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This manual has already been replaced.",
        )

    duplicate = await _find_same_content(db, user_id, car_id, digest)
    if duplicate is not None:
        log_event(logger, "document_dedup_skip", document_id=str(duplicate.id))
        return duplicate, False

    supersedes = old if old.status == "ready" else None
    if old.status == "failed":
        # A failed upload holds no vectors; replacing it is just a fresh upload.
        old.status = "superseded"
        old.superseded_at = datetime.now(timezone.utc)
        await db.commit()

    document = await _create_and_ingest(
        db, user_id, car_id, filename, content, digest, supersedes=supersedes
    )
    return document, True


async def refresh_document_status(
    db: AsyncSession, user_id: UUID, car_id: UUID, document_id: UUID
) -> Document:
    document = await get_document_or_404(db, user_id, car_id, document_id)
    if document.status != "pending":
        return document

    bucket, _, _ = _aws_configuration()
    if document.ingestion_job_id is None:
        try:
            document.ingestion_job_id = await asyncio.to_thread(kb.start_ingestion)
        except ClientError:
            logger.exception(
                "Could not start Knowledge Base ingestion (document_id=%s)",
                document.id,
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=AWS_FAILURE_DETAIL,
            ) from None
        if document.ingestion_job_id is None:
            return document
        await db.commit()

    try:
        document_status, failure_reason = await asyncio.to_thread(
            kb.get_document_status,
            f"s3://{bucket}/{document.s3_key}",
            document.ingestion_job_id,
        )
    except ClientError:
        logger.exception(
            "Could not query Knowledge Base document status (document_id=%s)",
            document.id,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=AWS_FAILURE_DETAIL,
        ) from None

    document.status = document_status
    document.error = failure_reason
    await db.commit()
    await db.refresh(document)
    return document


async def delete_document(
    db: AsyncSession, user_id: UUID, car_id: UUID, document_id: UUID
) -> None:
    document = await get_document_or_404(db, user_id, car_id, document_id)
    bucket, _, _ = _aws_configuration()
    keys = [document.s3_key, f"{document.s3_key}.metadata.json"]
    try:
        for key in keys:
            await asyncio.to_thread(storage.delete_object, bucket, key)
        await asyncio.to_thread(kb.start_ingestion)
    except ClientError:
        logger.exception("Could not delete document from storage (document_id=%s)", document.id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=AWS_FAILURE_DETAIL,
        ) from None

    await db.delete(document)
    await db.commit()
