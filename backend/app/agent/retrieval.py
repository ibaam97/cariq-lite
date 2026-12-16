import asyncio
import hashlib
import inspect
import logging
import time
from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.aws import aws_session
from app.core.config import get_settings
from app.core.db import SessionLocal
from app.core.logging import log_event
from app.services.documents import list_ready_documents
from app.services.llm_logging import log_llm_call

logger = logging.getLogger(__name__)
settings = get_settings()
bedrock_runtime_client = aws_session.client(
    "bedrock-agent-runtime",
    config=Config(
        retries={"max_attempts": 3, "mode": "standard"},
        read_timeout=15,
    ),
)
# Retrieve a wider candidate set; keep 5 by vector score, or 4 after reranking.
RETRIEVE_RESULTS = 10
KEEP_WITHOUT_RERANK = 5
RERANK_KEEP = 4
RERANK_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class SourceChunk:
    kb_chunk_id: str
    document_id: str
    filename: str
    page: int | None
    text: str
    score: float
    rerank_score: float | None = None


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
    if document is None:
        # Fall back to our own metadata attribute: some KB types report a
        # location that doesn't match the S3 URI we stored, which used to leave
        # chunks as "Unknown manual" with no document id (and zeroed the eval
        # retrieval-hit metric, which requires a document id).
        metadata_document_id = _metadata_value(metadata, "document_id")
        if metadata_document_id is not None:
            document = filename_by_uri.get(f"document_id:{metadata_document_id}")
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
    fail_fast_aws: bool = False,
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
    filename_by_uri.update(
        {f"document_id:{document.id}": document for document in ready_documents}
    )
    client = (
        aws_session.client(
            "bedrock-agent-runtime",
            config=Config(retries={"total_max_attempts": 1}, read_timeout=15),
        )
        if fail_fast_aws
        else bedrock_runtime_client
    )
    response = await asyncio.to_thread(
        client.retrieve,
        knowledgeBaseId=knowledge_base_id,
        retrievalQuery={"text": query},
        retrievalConfiguration={
            f"{settings.kb_search_type}SearchConfiguration": {
                "numberOfResults": RETRIEVE_RESULTS,
                # Only the car's current READY manuals: superseded or pending
                # versions can never be cited, even before the KB sync removes
                # their vectors.
                "filter": {
                    "andAll": [
                        {"equals": {"key": "car_id", "value": str(car_id)}},
                        {
                            "in": {
                                "key": "document_id",
                                "value": [str(document.id) for document in ready_documents],
                            }
                        },
                    ]
                },
            }
        },
    )
    chunks = [
        _make_chunk(result, filename_by_uri)
        for result in response.get("retrievalResults", [])
        if float(result.get("score") or 0) >= min_score
    ]
    chunks.sort(key=lambda chunk: chunk.score, reverse=True)
    if not getattr(settings, "rerank_enabled", False):
        return chunks[:KEEP_WITHOUT_RERANK]
    return await rerank_chunks(
        query,
        chunks[:RETRIEVE_RESULTS],
        user_id=user_id,
        fail_fast_aws=fail_fast_aws,
    )


def _rerank_region() -> str:
    return settings.rerank_region or settings.aws_region


def _rerank_client(fail_fast_aws: bool):
    return aws_session.client(
        "bedrock-agent-runtime",
        region_name=_rerank_region(),
        config=Config(
            retries=(
                {"total_max_attempts": 1}
                if fail_fast_aws
                else {"max_attempts": 2, "mode": "standard"}
            ),
            read_timeout=RERANK_TIMEOUT_SECONDS,
        ),
    )


async def rerank_chunks(
    query: str,
    chunks: list[SourceChunk],
    *,
    keep: int = RERANK_KEEP,
    user_id: UUID | None = None,
    llm_logger=None,
    fail_fast_aws: bool = False,
) -> list[SourceChunk]:
    """Reorder chunks with Bedrock Rerank; fall back to retrieval order on any error."""
    llm_logger = llm_logger or log_llm_call
    if len(chunks) <= 1:
        return chunks[:keep]
    started = time.monotonic()
    status = "failed"
    ranked: list[SourceChunk] = []
    try:
        response = await asyncio.to_thread(
            _rerank_client(fail_fast_aws).rerank,
            queries=[{"type": "TEXT", "textQuery": {"text": query}}],
            sources=[
                {
                    "type": "INLINE",
                    "inlineDocumentSource": {
                        "type": "TEXT",
                        "textDocument": {"text": chunk.text},
                    },
                }
                for chunk in chunks
            ],
            rerankingConfiguration={
                "type": "BEDROCK_RERANKING_MODEL",
                "bedrockRerankingConfiguration": {
                    "modelConfiguration": {
                        "modelArn": (
                            f"arn:aws:bedrock:{_rerank_region()}::foundation-model/"
                            f"{settings.rerank_model_id}"
                        )
                    },
                    "numberOfResults": min(keep, len(chunks)),
                },
            },
        )
        for item in response["results"]:
            chunk = chunks[int(item["index"])]
            ranked.append(replace(chunk, rerank_score=float(item["relevanceScore"])))
        if not ranked:
            raise ValueError("Rerank returned no results")
        status = "success"
    except Exception as error:
        if fail_fast_aws and isinstance(error, (BotoCoreError, ClientError)):
            raise
        logger.warning(
            "Rerank failed; using retrieval order (type=%s): %s",
            type(error).__name__,
            error,
        )
        ranked = []
    finally:
        try:
            logged = llm_logger(
                node="rerank",
                model=settings.rerank_model_id,
                prompt_version="n/a",
                prompt_hash="n/a",
                input_tokens=0,
                output_tokens=0,
                latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                status=status,
                user_id=user_id,
            )
            if inspect.isawaitable(logged):
                await logged
        except Exception:
            logger.exception("Best-effort rerank telemetry logging failed")
    result = ranked[:keep] if ranked else chunks[:keep]
    log_event(
        logger,
        "rerank",
        applied=bool(ranked),
        candidates=len(chunks),
        kept=len(result),
        latency_ms=max(0, int((time.monotonic() - started) * 1000)),
    )
    return result
