import asyncio
import json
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
from app.models.document import Document
from app.services import kb, storage
from app.services.cars import get_car_or_404

logger = logging.getLogger(__name__)
MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_DOCUMENTS_PER_CAR = 3
FAILED_UPLOAD_REASON = "Document upload or Knowledge Base ingestion failed."
AWS_FAILURE_DETAIL = "Document storage or Knowledge Base service is unavailable."
SCANNED_PDF_DETAIL = "PDF has no text layer (scanned?). OCR is not supported."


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


async def upload_document(
    db: AsyncSession,
    user_id: UUID,
    car_id: UUID,
    filename: str,
    content: bytes,
) -> Document:
    bucket, _, _ = _aws_configuration()
    await get_car_or_404(db, user_id, car_id)

    count_result = await db.execute(
        select(func.count(Document.id)).where(
            Document.user_id == user_id,
            Document.car_id == car_id,
            Document.status.in_(["pending", "ready"]),
        )
    )
    if count_result.scalar_one() >= MAX_DOCUMENTS_PER_CAR:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A car can have at most 3 pending or ready documents.",
        )

    document = Document(
        id=uuid4(),
        user_id=user_id,
        car_id=car_id,
        s3_key="",
        filename=filename[:255] or "manual.pdf",
    )
    document_id = document.id
    document.s3_key = f"manuals/{user_id}/{car_id}/{document_id}.pdf"
    db.add(document)
    await db.commit()
    await db.refresh(document)

    metadata_key = f"{document.s3_key}.metadata.json"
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
        ingestion_job_id = await asyncio.to_thread(kb.start_ingestion)
    except ClientError:
        logger.exception("Document upload or ingestion failed (document_id=%s)", document_id)
        await _mark_upload_failed(db, document)
        await _cleanup_objects(bucket, uploaded_keys, document_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=AWS_FAILURE_DETAIL,
        ) from None

    document.ingestion_job_id = ingestion_job_id
    await db.commit()
    await db.refresh(document)
    return document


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
