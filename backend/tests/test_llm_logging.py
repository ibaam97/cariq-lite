from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base
from app.models.llm_call import LLMCall
from app.services import llm_logging


@pytest.mark.asyncio
async def test_llm_call_is_persisted_with_prompt_and_usage_metadata(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    monkeypatch.setattr(llm_logging, "SessionLocal", session_factory)
    user_id = uuid4()

    await llm_logging.log_llm_call(
        node="agent",
        model="test-model",
        prompt_version="v1",
        prompt_hash="a" * 64,
        input_tokens=31,
        output_tokens=8,
        latency_ms=127,
        status="success",
        user_id=user_id,
    )

    async with session_factory() as session:
        call = (await session.execute(select(LLMCall))).scalar_one()
    assert call.user_id == user_id
    assert call.node == "agent"
    assert call.prompt_hash == "a" * 64
    assert call.input_tokens == 31
    assert call.output_tokens == 8
    assert call.currency == "GBP"
    assert call.status == "success"
    await engine.dispose()


@pytest.mark.asyncio
async def test_llm_call_insert_failure_is_best_effort(monkeypatch, caplog):
    class FailedSession:
        async def __aenter__(self):
            raise SQLAlchemyError("database unavailable")

        async def __aexit__(self, *_):
            return False

    monkeypatch.setattr(llm_logging, "SessionLocal", FailedSession)

    await llm_logging.log_llm_call(
        node="agent",
        model="test-model",
        prompt_version="v1",
        prompt_hash="b" * 64,
        input_tokens=0,
        output_tokens=0,
        latency_ms=0,
        status="failed",
        user_id=None,
    )

    assert "Could not persist LLM call telemetry" in caplog.text
