import asyncio
import logging
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, status
from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.agent.graph import build_graph
from app.agent.prompts import DIAGNOSIS_PROMPT
from app.core.config import get_settings
from app.models.car import Car
from app.models.conversation import Conversation
from app.models.diagnosis_result import DiagnosisResultRecord
from app.models.document import Document
from app.models.message import Message
from app.models.user import User
from app.schemas.conversations import DiagnosisTurnResponse
from app.schemas.diagnosis import DiagnosisResult
from app.services.documents import list_ready_documents
from app.services.llm_logging import log_llm_call

logger = logging.getLogger(__name__)
MAX_USER_TURNS = 6
GRAPH_TIMEOUT_SECONDS = 60


class DiagnosisFailedError(Exception):
    pass


@lru_cache
def get_graph():
    return build_graph()


async def create_conversation(
    db: AsyncSession, user_id: UUID, car_id: UUID
) -> Conversation:
    conversation = Conversation(
        user_id=user_id,
        car_id=car_id,
        status="active",
        prompt_version=DIAGNOSIS_PROMPT.version,
        prompt_hash=DIAGNOSIS_PROMPT.sha256,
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
    return [
        HumanMessage(content=message.content)
        if message.role == "user"
        else AIMessage(content=message.content)
        for message in result.scalars().all()
    ]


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
        Message(role="user", content=user_content, created_at=created_at)
    )
    conversation.messages.append(
        Message(
            role="assistant",
            content=assistant_content,
            created_at=created_at + timedelta(microseconds=1),
        )
    )
    if outcome == "result":
        conversation.status = "complete"
        conversation.diagnosis_result = DiagnosisResultRecord(
            result=diagnosis.model_dump(mode="json"),
            sources=sources,
            origin=origin or "model",
            needs_review=bool(review_reasons),
            review_reasons=review_reasons,
        )
    await db.commit()


async def submit_message(
    db: AsyncSession,
    user_id: UUID,
    conversation_id: UUID,
    content: str,
) -> dict:
    conversation = await _get_conversation_for_turn(db, user_id, conversation_id)
    if conversation.status != "active":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conversation is not active.",
        )

    user_turns = await _count_user_turns(db, user_id, conversation_id)
    if user_turns >= MAX_USER_TURNS:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conversation has reached the six-turn limit.",
        )

    ready_documents = await list_ready_documents(db, user_id, conversation.car_id)
    history = await _history(db, user_id, conversation_id)
    history.append(HumanMessage(content=content))
    force_submit = user_turns + 1 >= MAX_USER_TURNS
    graph_config = {
        "configurable": {
            "car_id": str(conversation.car_id),
            "user_id": str(user_id),
            "conversation_id": str(conversation.id),
            "llm_logger": log_llm_call,
            "car_context": _car_context(conversation.car),
            "manual_status": _manual_context(ready_documents),
            "manual_ready": bool(ready_documents),
            "turn_info": (
                f"User turn {user_turns + 1} of {MAX_USER_TURNS}. "
                "This is text-only; no image was supplied."
            ),
        }
    }

    try:
        async with asyncio.timeout(GRAPH_TIMEOUT_SECONDS):
            output = await get_graph().ainvoke(
                {
                    "messages": history,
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
                },
                config=graph_config,
            )
    except TimeoutError:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Diagnosis timed out. Please try again.",
        ) from None
    except (ClientError, BotoCoreError):
        logger.exception("Bedrock diagnosis failed (conversation_id=%s)", conversation_id)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Diagnosis service is unavailable.",
        ) from None

    outcome = output.get("outcome")
    if outcome == "failed":
        raise DiagnosisFailedError
    if outcome == "question":
        question = output.get("question")
        if not question:
            raise DiagnosisFailedError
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
        )
        return {"type": "question", "question": question}
    if outcome != "result" or output.get("result") is None:
        raise DiagnosisFailedError

    diagnosis: DiagnosisResult = output["result"]
    sources = _resolved_sources(diagnosis, output.get("sources", {}))
    review_reasons = list(output.get("review_reasons", []))
    await _persist_successful_turn(
        db,
        conversation,
        content,
        diagnosis.summary,
        outcome,
        diagnosis,
        sources,
        output.get("origin"),
        review_reasons,
    )
    response = DiagnosisTurnResponse(
        result=diagnosis,
        sources=sources,
        needs_review=bool(review_reasons),
        review_reasons=review_reasons,
    )
    return response.model_dump(mode="json")


async def get_conversation(
    db: AsyncSession, user_id: UUID, conversation_id: UUID
) -> dict:
    conversation = await get_conversation_or_404(db, user_id, conversation_id)
    diagnosis_record = conversation.diagnosis_result
    return {
        "id": conversation.id,
        "status": conversation.status,
        "prompt_version": conversation.prompt_version,
        "messages": conversation.messages,
        "result": diagnosis_record.result if diagnosis_record else None,
        "sources": diagnosis_record.sources if diagnosis_record else None,
        "needs_review": diagnosis_record.needs_review if diagnosis_record else None,
        "review_reasons": (
            diagnosis_record.review_reasons if diagnosis_record else None
        ),
    }
