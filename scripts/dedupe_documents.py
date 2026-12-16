"""Stage 9 one-off: backfill content hashes and supersede duplicate manuals.

Documents uploaded before Stage 9 have no content_sha256, so the same PDF could
be ingested twice for one car (the eval car has two ready copies). This script:

1. backfills content_sha256 for ready/pending documents by reading the PDF from S3;
2. for each car, keeps the NEWEST ready document per distinct hash and marks the
   older copies `superseded`, deleting their PDF + .metadata.json from S3;
3. starts ONE Knowledge Base sync so Bedrock removes the duplicates' vectors.

Dry run by default (prints the plan, changes nothing). Pass --apply to act.

    cd backend && uv run python ../scripts/dedupe_documents.py           # dry run
    cd backend && uv run python ../scripts/dedupe_documents.py --apply
"""

import argparse
import asyncio
import hashlib
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.models.document import Document  # noqa: E402


def _read_object(bucket: str, key: str) -> bytes:
    from app.core.aws import aws_session

    client = aws_session.client("s3")
    return client.get_object(Bucket=bucket, Key=key)["Body"].read()


async def run(apply: bool) -> int:
    settings = get_settings()
    bucket = settings.s3_uploads_bucket
    if not bucket:
        print("S3_UPLOADS_BUCKET is not configured.")
        return 2

    async with SessionLocal() as db:
        documents = list(
            (
                await db.execute(
                    select(Document)
                    .where(Document.status.in_(["ready", "pending"]))
                    .order_by(Document.car_id, Document.created_at)
                )
            ).scalars()
        )

        backfilled = 0
        for document in documents:
            if document.content_sha256:
                continue
            body = await asyncio.to_thread(_read_object, bucket, document.s3_key)
            digest = hashlib.sha256(body).hexdigest()
            print(f"hash  {document.id}  {document.filename}  {digest[:12]}…")
            # Set in memory for the plan; only committed with --apply.
            document.content_sha256 = digest
            backfilled += 1

        groups: dict[tuple, list[Document]] = defaultdict(list)
        for document in documents:
            if document.status == "ready":
                groups[(document.car_id, document.content_sha256)].append(document)

        to_supersede: list[Document] = []
        for (car_id, digest), copies in groups.items():
            if len(copies) < 2:
                continue
            keep = max(copies, key=lambda d: (d.created_at, str(d.id)))
            for copy in copies:
                if copy.id != keep.id:
                    to_supersede.append(copy)
                    print(
                        f"supersede  car={car_id}  {copy.id} ({copy.filename}, "
                        f"{copy.created_at:%Y-%m-%d})  keep={keep.id}"
                    )

        print(
            f"\n{len(documents)} active documents, {backfilled} hashes to backfill, "
            f"{len(to_supersede)} duplicate(s) to supersede."
        )
        if not apply:
            await db.rollback()
            print("Dry run: nothing changed. Re-run with --apply to act.")
            return 0

        from app.services import kb, storage

        now = datetime.now(timezone.utc)
        for document in to_supersede:
            document.status = "superseded"
            document.superseded_at = now
        await db.commit()

        for document in to_supersede:
            for key in (document.s3_key, f"{document.s3_key}.metadata.json"):
                try:
                    await asyncio.to_thread(storage.delete_object, bucket, key)
                except Exception as error:  # report and continue
                    print(f"WARNING: could not delete s3://{bucket}/{key}: {error}")

        if to_supersede:
            job_id = await asyncio.to_thread(kb.start_ingestion)
            print(f"Started Knowledge Base sync: {job_id or 'already running (will pick up)'}")
        print("Applied.")
        return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="Make the changes (default: dry run).")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run(args.apply)))


if __name__ == "__main__":
    main()
