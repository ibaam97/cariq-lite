import asyncio
import hashlib
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from botocore.config import Config

from app.core.aws import aws_session
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.services.documents import list_ready_documents

settings = get_settings()
bedrock_runtime_client = aws_session.client(
    "bedrock-agent-runtime",
    config=Config(
        retries={"max_attempts": 3, "mode": "standard"},
        read_timeout=15,
    ),
)


@dataclass(frozen=True)
class SourceChunk:
    kb_chunk_id: str
    document_id: str
    filename: str
    page: int | None
    text: str
    score: float


async def _ready_documents(
    user_id: UUID, car_id: UUID, session_factory=SessionLocal
):
    async with session_factory() as db:
        return await list_ready_documents(db, user_id, car_id)


def _metadata_value(metadata: dict[str, Any], key: str) -> Any:
    if key in metadata:
        return metadata[key]
    normalized_key = key.lower()
    for candidate, value in metadata.items():
        if candidate.lower() == normalized_key:
            return value
    return None


def _page_number(value: Any) -> int | None:
    if value is None:
        return None
    try:
        page = int(value)
    except (TypeError, ValueError):
        return None
    return page if page > 0 else None


def _make_chunk(result: dict[str, Any], filename_by_uri: dict[str, Any]) -> SourceChunk:
    metadata = result.get("metadata") or {}
    location = result.get("location") or {}
    s3_location = location.get("s3Location") or {}
    uri = _metadata_value(metadata, "x-amz-bedrock-kb-source-uri") or s3_location.get(
        "uri", ""
    )
    document = filename_by_uri.get(uri)
    document_id = str(document.id) if document is not None else ""
    filename = document.filename if document is not None else "Unknown manual"
    text = (result.get("content") or {}).get("text") or ""
    chunk_id = _metadata_value(metadata, "x-amz-bedrock-kb-chunk-id")
    if not chunk_id:
        digest = hashlib.sha256(f"{uri}\0{text}".encode("utf-8")).hexdigest()
        chunk_id = digest
    return SourceChunk(
        kb_chunk_id=str(chunk_id),
        document_id=document_id,
        filename=filename,
        page=_page_number(
            _metadata_value(metadata, "x-amz-bedrock-kb-document-page-number")
        ),
        text=text,
        score=float(result.get("score") or 0),
    )


async def search_manual(
    query: str,
    *,
    car_id: UUID,
    min_score: float,
    user_id: UUID,
    session_factory=SessionLocal,
) -> list[SourceChunk]:
    ready_documents = await _ready_documents(user_id, car_id, session_factory)
    if not ready_documents:
        return []

    bucket = settings.s3_uploads_bucket
    knowledge_base_id = settings.kb_id
    if not bucket or not knowledge_base_id:
        raise RuntimeError("Knowledge Base retrieval is not configured")
    filename_by_uri = {
        f"s3://{bucket}/{document.s3_key}": document for document in ready_documents
    }
    response = await asyncio.to_thread(
        bedrock_runtime_client.retrieve,
        knowledgeBaseId=knowledge_base_id,
        retrievalQuery={"text": query},
        retrievalConfiguration={
            f"{settings.kb_search_type}SearchConfiguration": {
                "numberOfResults": 10,
                "filter": {"equals": {"key": "car_id", "value": str(car_id)}},
            }
        },
    )
    chunks = [
        _make_chunk(result, filename_by_uri)
        for result in response.get("retrievalResults", [])
        if float(result.get("score") or 0) >= min_score
    ]
    chunks.sort(key=lambda chunk: chunk.score, reverse=True)
    return chunks[:5]
