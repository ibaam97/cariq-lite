import logging
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from app.core.db import SessionLocal
from app.models.llm_call import LLMCall

logger = logging.getLogger(__name__)


async def log_llm_call(
    *,
    node: str,
    model: str,
    prompt_version: str,
    prompt_hash: str,
    input_tokens: int,
    output_tokens: int,
    latency_ms: int,
    status: str,
    user_id: UUID | str | None,
) -> None:
    try:
        async with SessionLocal() as db:
            db.add(
                LLMCall(
                    user_id=UUID(str(user_id)) if user_id is not None else None,
                    node=node,
                    model=model,
                    prompt_version=prompt_version,
                    prompt_hash=prompt_hash,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                    status=status,
                )
            )
            await db.commit()
    except (SQLAlchemyError, ValueError, TypeError):
        logger.exception("Could not persist LLM call telemetry")
