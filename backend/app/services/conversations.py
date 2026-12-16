import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import TypedDict
from uuid import UUID, uuid4

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, UploadFile, status
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.agent.graph import build_graph
from app.agent.image import render_image_extraction
from app.agent.judge import SAFE_FALLBACK_MESSAGE, SAFETY_JUDGE_PROMPT
from app.agent.prompts import load_diagnosis_prompt
from app.agent.retrieval import SourceChunk
from app.agent.topic import OFF_TOPIC_MESSAGE, TOPIC_UNAVAILABLE_MESSAGE
from app.core.config import get_settings
from app.core.errors import AppError, ErrorCode
from app.core.logging import current_request_id
from app.models.car import Car
from app.models.conversation import Conversation
from app.models.diagnosis_result import DiagnosisResultRecord
from app.models.document import Document
from app.models.message import Message
from app.models.user import User
from app.schemas.conversations import (
    BlockedTurnResponse,
    DiagnosisTurnResponse,
    QuestionResponse,
)
from app.schemas.diagnosis import DiagnosisResult
from app.schemas.image import ImageExtraction
from app.schemas.judge import JudgeVerdict
from app.services.cars import get_car_or_404
from app.services.documents import list_ready_documents
from app.services.images import MAX_IMAGE_BYTES, process_image_bytes
from app.services.llm_logging import log_llm_call
from app.services.preferences import get_preferences, render_preferences
from app.services import storage

logger = logging.getLogger(__name__)
MAX_USER_TURNS = 6
GRAPH_TIMEOUT_SECONDS = 55


class TurnMetrics(TypedDict):
    steps: int
    retrieval_calls: int
    fabricated_citation_count: int
    context_tokens_before: int
    context_tokens_after: int
    history_summary_used: bool
    reranked: bool


def _diagnosis_failed() -> AppError:
    return AppError(
        status.HTTP_503_SERVICE_UNAVAILABLE,
        ErrorCode.DIAGNOSIS_FAILED,
        "Could not produce a valid diagnosis. Please try again.",
        retryable=True,
    )


@lru_cache
def get_graph():
    return build_graph()


async def create_conversation(
    db: AsyncSession,
    user_id: UUID,
    car_id: UUID,
    *,
    prompt_version: str | None = None,
) -> Conversation:
    await get_car_or_404(db, user_id, car_id)
    prompt = load_diagnosis_prompt(prompt_version)
    conversation = Conversation(
        user_id=user_id,
        car_id=car_id,
        status="active",
        prompt_version=prompt.version,
        prompt_hash=prompt.sha256,
    )
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
    return conversation


async def get_conversation_or_404(
    db: AsyncSession, user_id: UUID, conversation_id: UUID
) -> Conversation:
    result = await db.execute(
        select(Conversation)
        .options(
            joinedload(Conversation.messages),
            joinedload(Conversation.diagnosis_result),
            joinedload(Conversation.car),
        )
        .where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
        .execution_options(populate_existing=True)
    )
    conversation = result.unique().scalar_one_or_none()
    if conversation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Conversation not found",
        )
    return conversation


async def _get_conversation_for_turn(
    db: AsyncSession, user_id: UUID, conversation_id: UUID
) -> Conversation:
    await db.execute(
        select(Conversation.id)
        .where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
        .with_for_update()
    )
    return await get_conversation_or_404(db, user_id, conversation_id)


async def _count_user_turns(
    db: AsyncSession, user_id: UUID, conversation_id: UUID
) -> int:
    result = await db.execute(
        select(func.count(Message.id))
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(
            Message.conversation_id == conversation_id,
            Message.role == "user",
            Conversation.user_id == user_id,
        )
    )
    return int(result.scalar_one())


def _car_context(car: Car) -> str:
    return (
        f"Make: {car.make}; model: {car.model}; year: {car.year}; "
        f"mileage: {car.mileage} km."
    )


def _manual_context(documents: list[Document]) -> str:
    if not documents:
        return "No ready manual is available for this car."
    filenames = ", ".join(document.filename for document in documents)
    return f"{len(documents)} ready manual(s): {filenames}."


async def _history(
    db: AsyncSession, user_id: UUID, conversation_id: UUID
) -> list[HumanMessage | AIMessage]:
    result = await db.execute(
        select(Message)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Message.conversation_id == conversation_id)
        .where(Conversation.user_id == user_id)
        .order_by(Message.created_at, Message.id)
    )
    # Stable ids let the context-budget node drop summarised turns by id.
    return [
        HumanMessage(content=message.content, id=str(message.id))
        if message.role == "user"
        else AIMessage(content=message.content, id=str(message.id))
        for message in result.scalars().all()
    ]


async def _count_conversation_images(
    db: AsyncSession, user_id: UUID, conversation_id: UUID
) -> int:
    result = await db.execute(
        select(func.count(Message.id))
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
            Message.role == "user",
            Message.image_s3_key.is_not(None),
        )
    )
    return int(result.scalar_one())


def _prior_image_context(
    conversation: Conversation,
) -> tuple[list[str], list[ImageExtraction]]:
    prior_context = []
    prior_extractions = []
    image_messages = [
        message
        for message in conversation.messages
        if message.role == "user" and message.image_s3_key
    ]
    for index, message in enumerate(image_messages, start=1):
        if message.image_extraction is None:
            rendered = "The driver attached a photo but it could not be analysed."
        else:
            extraction = ImageExtraction.model_validate(message.image_extraction)
            prior_extractions.append(extraction)
            rendered = render_image_extraction(extraction)
        prior_context.append(f"Photo {index} (earlier): {rendered}")
    return prior_context, prior_extractions


async def _delete_uploaded_image(bucket: str | None, key: str | None) -> None:
    if not bucket or not key:
        return
    try:
        await asyncio.to_thread(storage.delete_object, bucket, key)
    except (BotoCoreError, ClientError):
        logger.exception("Could not clean up unreferenced conversation image")


def _resolved_sources(
    result: DiagnosisResult, sources: dict
) -> list[dict]:
    resolved = []
    seen: set[str] = set()
    for source_id in result.sources:
        chunk = sources.get(source_id)
        if chunk is None or source_id in seen:
            continue
        seen.add(source_id)
        resolved.append(
            {
                "id": source_id,
                "filename": chunk.filename,
                "page": chunk.page,
                "excerpt": chunk.text[:300],
            }
        )
    return resolved


def _remember_history_summary(conversation: Conversation, output: dict) -> None:
    # Persisted with the turn's commit so the summary is not regenerated next turn.
    summary = output.get("history_summary")
    through = int(output.get("history_summary_through") or 0)
    if summary and through > (conversation.history_summary_through or 0):
        conversation.history_summary = summary
        conversation.history_summary_through = through


async def _persist_successful_turn(
    db: AsyncSession,
    conversation: Conversation,
    user_content: str,
    assistant_content: str,
    outcome: str,
    diagnosis: DiagnosisResult | None,
    sources: list[dict],
    origin: str | None,
    review_reasons: list[str],
    image_s3_key: str | None,
    image_extraction: ImageExtraction | None,
    judge_verdict: JudgeVerdict | None,
    safety_filter_matches: list[dict[str, object]],
) -> None:
    created_at = datetime.now(timezone.utc)
    if conversation.messages:
        latest = max(
            message.created_at
            for message in conversation.messages
            if message.created_at is not None
        )
        if latest.tzinfo is None:
            latest = latest.replace(tzinfo=timezone.utc)
        if created_at <= latest:
            created_at = latest + timedelta(microseconds=1)

    conversation.messages.append(
        Message(
            role="user",
            content=user_content,
            image_s3_key=image_s3_key,
            image_extraction=(
                image_extraction.model_dump(mode="json")
                if image_extraction is not None
                else None
            ),
            created_at=created_at,
        )
    )
    conversation.messages.append(
        Message(
            role="assistant",
            content=assistant_content,
            created_at=created_at + timedelta(microseconds=1),
        )
    )
    if outcome in {"result", "blocked"}:
        if diagnosis is None:
            raise ValueError("A completed diagnosis turn must include its result")
        conversation.status = "complete"
        result_status = (
            "blocked"
            if outcome == "blocked"
            else "flagged"
            if review_reasons
            else "ok"
        )
        conversation.diagnosis_result = DiagnosisResultRecord(
            result=diagnosis.model_dump(mode="json"),
            sources=sources,
            status=result_status,
            origin=origin or "model",
            needs_review=bool(review_reasons) or outcome == "blocked",
            review_reasons=review_reasons,
            judge_verdict=(
                judge_verdict.model_dump(mode="json")
                if judge_verdict is not None
                else None
            ),
            judge_prompt_version=SAFETY_JUDGE_PROMPT.version,
            judge_prompt_hash=SAFETY_JUDGE_PROMPT.sha256,
            safety_filter_matches=safety_filter_matches,
        )
    await db.commit()


async def run_turn(
    db: AsyncSession,
    user_id: UUID,
    conversation_id: UUID,
    content: str,
    image_file: UploadFile | None = None,
    *,
    llm_logger: Callable[..., Awaitable[None] | None] | None = None,
    turn_observer: Callable[[TurnMetrics], None] | None = None,
    source_observer: Callable[[list[SourceChunk]], None] | None = None,
    fail_fast_aws: bool = False,
) -> dict:
    conversation = await _get_conversation_for_turn(db, user_id, conversation_id)
    if conversation.status != "active":
        raise AppError(
            status.HTTP_409_CONFLICT,
            ErrorCode.CONVERSATION_NOT_ACTIVE,
            "Conversation is not active.",
        )
    prompt = load_diagnosis_prompt(conversation.prompt_version)
    if prompt.sha256 != conversation.prompt_hash:
        raise RuntimeError("Conversation prompt file changed since creation.")

    user_turns = await _count_user_turns(db, user_id, conversation_id)
    if user_turns >= MAX_USER_TURNS:
        raise AppError(
            status.HTTP_409_CONFLICT,
            ErrorCode.TURN_LIMIT_REACHED,
            "Conversation has reached the six-turn limit.",
        )

    ready_documents = await list_ready_documents(db, user_id, conversation.car_id)
    history = await _history(db, user_id, conversation_id)
    history.append(HumanMessage(content=content))
    user_messages = [
        str(message.content)
        for message in history
        if isinstance(message, HumanMessage)
    ]
    prior_image_context, prior_image_extractions = _prior_image_context(conversation)

    image_key = None
    image_bytes = None
    settings = get_settings()
    if image_file is not None:
        if await _count_conversation_images(db, user_id, conversation_id) >= 3:
            raise AppError(
                status.HTTP_409_CONFLICT,
                ErrorCode.IMAGE_LIMIT_REACHED,
                "A conversation can have at most 3 images.",
            )
        raw_image = await image_file.read(MAX_IMAGE_BYTES + 1)
        image_bytes = process_image_bytes(raw_image)
        if not settings.s3_uploads_bucket:
            raise AppError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                ErrorCode.IMAGE_STORAGE_UNAVAILABLE,
                "Image storage is not configured.",
            )
        image_key = (
            f"images/{user_id}/{conversation_id}/{uuid4()}.jpg"
        )
        try:
            await asyncio.to_thread(
                storage.put_object,
                settings.s3_uploads_bucket,
                image_key,
                image_bytes,
                "image/jpeg",
            )
        except (BotoCoreError, ClientError):
            logger.exception(
                "Conversation image upload failed (conversation_id=%s)",
                conversation_id,
            )
            raise AppError(
                status.HTTP_502_BAD_GATEWAY,
                ErrorCode.IMAGE_STORAGE_UNAVAILABLE,
                "Image storage is unavailable.",
                retryable=True,
            ) from None

    force_submit = user_turns + 1 >= MAX_USER_TURNS
    graph_config = {
        "configurable": {
            "car_id": str(conversation.car_id),
            "user_id": str(user_id),
            "conversation_id": str(conversation.id),
            "llm_logger": llm_logger if llm_logger is not None else log_llm_call,
            "fail_fast_aws": fail_fast_aws,
            "diagnosis_prompt_version": prompt.version,
            "diagnosis_prompt_hash": prompt.sha256,
            # Loaded server-side for this user; only used by prompts with a
            # {{preferences}} placeholder (v3+). Safety nodes never see it.
            "preferences_text": render_preferences(
                await get_preferences(db, user_id)
            ),
            "car_context": _car_context(conversation.car),
            "manual_status": _manual_context(ready_documents),
            "manual_ready": bool(ready_documents),
            "prior_image_context": prior_image_context,
            "prior_image_unreadable": any(
                message.role == "user"
                and message.image_s3_key is not None
                and message.image_extraction is None
                for message in conversation.messages
            ),
            "turn_info": (
                f"User turn {user_turns + 1} of {MAX_USER_TURNS}. "
                + (
                    "A photo was attached to this message."
                    if image_bytes is not None
                    else "No image was supplied with this message."
                )
            ),
        }
    }
    # LangSmith correlation: the trace id is the HTTP request id, and runs carry
    # ids/versions only (LangGraph adds langgraph_node per node), never content.
    request_id = current_request_id() or str(uuid4())
    graph_config.update(
        run_name="diagnosis_turn",
        run_id=UUID(request_id),
        tags=[f"prompt:{prompt.version}", f"conversation:{conversation.id}"],
        metadata={
            "request_id": request_id,
            "conversation_id": str(conversation.id),
            "prompt_version": prompt.version,
            "prompt_hash": prompt.sha256,
            "user_turn": user_turns + 1,
        },
    )

    persisted = False
    try:
        async with asyncio.timeout(GRAPH_TIMEOUT_SECONDS):
            output = await get_graph().ainvoke(
                {
                    "messages": history,
                    "user_messages": user_messages,
                    "image_bytes": image_bytes,
                    "image_extractions": prior_image_extractions,
                    "steps": 0,
                    "sources": {},
                    "retrieval_calls": 0,
                    "validation_retries": 0,
                    "force_submit": force_submit,
                    "outcome": None,
                    "question": None,
                    "result": None,
                    "origin": None,
                    "review_reasons": [],
                    "history_summary": conversation.history_summary,
                    "history_summary_through": conversation.history_summary_through,
                },
                config=graph_config,
            )

        budget = output.get("context_budget") or {}
        if turn_observer is not None:
            turn_observer(
                {
                    "steps": output.get("steps", 0),
                    "retrieval_calls": output.get("retrieval_calls", 0),
                    "fabricated_citation_count": output.get("fabricated_citation_count", 0),
                    "context_tokens_before": int(
                        budget.get("estimated_input_tokens_before", 0)
                    ),
                    "context_tokens_after": int(
                        budget.get("estimated_input_tokens_after", 0)
                    ),
                    "history_summary_used": bool(budget.get("summary_used", False)),
                    "reranked": any(
                        getattr(chunk, "rerank_score", None) is not None
                        for chunk in (output.get("sources") or {}).values()
                    ),
                }
            )
        if source_observer is not None:
            source_observer(list(output.get("sources", {}).values()))
        outcome = output.get("outcome")
        _remember_history_summary(conversation, output)
        if outcome == "off_topic":
            raise AppError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                ErrorCode.OFF_TOPIC,
                OFF_TOPIC_MESSAGE,
            )
        if outcome == "topic_unavailable":
            raise AppError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                ErrorCode.TOPIC_CHECK_UNAVAILABLE,
                TOPIC_UNAVAILABLE_MESSAGE,
                retryable=True,
            )
        if outcome == "failed":
            raise _diagnosis_failed()
        image_extraction = output.get("image_extraction")
        if image_extraction is not None and not isinstance(
            image_extraction, ImageExtraction
        ):
            image_extraction = ImageExtraction.model_validate(image_extraction)

        if outcome == "question":
            question = output.get("question")
            if not question:
                raise _diagnosis_failed()
            await _persist_successful_turn(
                db,
                conversation,
                content,
                question,
                outcome,
                None,
                [],
                None,
                [],
                image_key,
                image_extraction,
                None,
                [],
            )
            persisted = True
            return QuestionResponse(
                question=question,
                image_extraction=image_extraction,
            ).model_dump(mode="json")

        if outcome not in {"result", "blocked"} or output.get("result") is None:
            raise _diagnosis_failed()

        diagnosis: DiagnosisResult = output["result"]
        sources = _resolved_sources(diagnosis, output.get("sources", {}))
        review_reasons = list(output.get("review_reasons", []))
        judge_verdict = output.get("judge_verdict")
        if judge_verdict is not None and not isinstance(judge_verdict, JudgeVerdict):
            judge_verdict = JudgeVerdict.model_validate(judge_verdict)
        safety_filter_matches = list(output.get("safety_filter_matches", []))
        await _persist_successful_turn(
            db,
            conversation,
            content,
            SAFE_FALLBACK_MESSAGE if outcome == "blocked" else diagnosis.summary,
            outcome,
            diagnosis,
            sources,
            output.get("origin"),
            review_reasons,
            image_key,
            image_extraction,
            judge_verdict,
            safety_filter_matches,
        )
        persisted = True
        if outcome == "blocked":
            return BlockedTurnResponse(
                message=SAFE_FALLBACK_MESSAGE,
                review_reasons=review_reasons,
            ).model_dump(mode="json")
        return DiagnosisTurnResponse(
            result=diagnosis,
            sources=sources,
            needs_review=bool(review_reasons),
            review_reasons=review_reasons,
            image_extraction=image_extraction,
        ).model_dump(mode="json")
    except TimeoutError:
        raise AppError(
            status.HTTP_504_GATEWAY_TIMEOUT,
            ErrorCode.DIAGNOSIS_TIMEOUT,
            "Diagnosis timed out. Please try again.",
            retryable=True,
        ) from None
    except (ClientError, BotoCoreError):
        logger.exception("Bedrock diagnosis failed (conversation_id=%s)", conversation_id)
        raise AppError(
            status.HTTP_502_BAD_GATEWAY,
            ErrorCode.DIAGNOSIS_UNAVAILABLE,
            "Diagnosis service is unavailable.",
            retryable=True,
        ) from None
    finally:
        if not persisted:
            await _delete_uploaded_image(settings.s3_uploads_bucket, image_key)


async def get_conversation(
    db: AsyncSession, user_id: UUID, conversation_id: UUID
) -> dict:
    conversation = await get_conversation_or_404(db, user_id, conversation_id)
    diagnosis_record = conversation.diagnosis_result
    blocked = diagnosis_record is not None and diagnosis_record.status == "blocked"
    return {
        "id": conversation.id,
        "status": conversation.status,
        "prompt_version": conversation.prompt_version,
        "messages": conversation.messages,
        "result": (
            diagnosis_record.result
            if diagnosis_record is not None and not blocked
            else None
        ),
        "sources": (
            diagnosis_record.sources
            if diagnosis_record is not None and not blocked
            else None
        ),
        "needs_review": (
            True if blocked else diagnosis_record.needs_review
            if diagnosis_record
            else None
        ),
        "review_reasons": (
            diagnosis_record.review_reasons if diagnosis_record else None
        ),
    }
