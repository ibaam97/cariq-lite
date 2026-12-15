"""Agent context budget: keep recent turns verbatim, summarise older ones."""

import asyncio
import inspect
import json
import logging
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage

from app.agent.prompts import load_prompt
from app.core.config import get_settings
from app.core.llm_provider import get_llm_provider
from app.services.llm_logging import log_llm_call

logger = logging.getLogger(__name__)
HISTORY_SUMMARY_PROMPT = load_prompt("history_summary_v1.md")
HISTORY_SUMMARY_TIMEOUT_SECONDS = 15
HISTORY_SUMMARY_ATTEMPTS = 2
HISTORY_SUMMARY_MAX_CHARS = 1200


def summary_model_id() -> str | None:
    settings = get_settings()
    return (
        settings.bedrock_summary_model_id
        or settings.bedrock_topic_model_id
        or settings.bedrock_judge_model_id
    )


def _make_model():
    model_id = summary_model_id()
    if not model_id:
        raise RuntimeError("The Bedrock history-summary model is not configured")
    return get_llm_provider().create_chat_model(
        model_id=model_id,
        temperature=0,
        max_tokens=400,
    )


def estimate_tokens(messages: list[AnyMessage]) -> int:
    # Rough chars/4 heuristic; the real count comes from llm_calls.input_tokens.
    return sum(len(str(message.content)) for message in messages) // 4


def split_history(
    messages: list[AnyMessage], keep_turns: int
) -> tuple[list[AnyMessage], list[AnyMessage]]:
    """Split chat history into (older, recent).

    ``recent`` holds the last ``keep_turns`` completed user/assistant pairs plus
    the current user message; ``older`` is everything before that.
    """
    if keep_turns < 0:
        raise ValueError("keep_turns must be non-negative")
    user_positions = [
        index
        for index, message in enumerate(messages)
        if isinstance(message, HumanMessage)
    ]
    # The current turn is the final user message; keep_turns pairs precede it.
    cut = user_positions[-(keep_turns + 1)] if len(user_positions) > keep_turns else 0
    return list(messages[:cut]), list(messages[cut:])


def _response_text(output: Any) -> str:
    if not isinstance(output, AIMessage):
        raise ValueError("History summary response is not an assistant message")
    if isinstance(output.content, str):
        text = output.content
    elif isinstance(output.content, list):
        text = "\n".join(
            block["text"]
            for block in output.content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    else:
        text = ""
    text = text.strip()
    if not text:
        raise ValueError("History summary response did not contain text")
    return text[:HISTORY_SUMMARY_MAX_CHARS]


async def summarize_history(
    *,
    older_messages: list[AnyMessage],
    previous_summary: str | None,
    user_id: UUID,
    model_factory: Callable[[], Any] | None = None,
    llm_logger=None,
    timeout_seconds: float = HISTORY_SUMMARY_TIMEOUT_SECONDS,
    attempts: int = HISTORY_SUMMARY_ATTEMPTS,
) -> str | None:
    """Return a compact summary of ``older_messages`` or None if unavailable."""
    llm_logger = llm_logger or log_llm_call
    try:
        model = (model_factory or _make_model)()
    except (RuntimeError, ValueError):
        logger.exception("Could not initialize the history summariser")
        return None
    payload = json.dumps(
        {
            "previous_summary": previous_summary,
            "older_messages": [
                {"role": message.type, "content": str(message.content)}
                for message in older_messages
                if isinstance(message, (HumanMessage, AIMessage))
            ],
        },
        ensure_ascii=False,
    )
    messages = [
        SystemMessage(content=HISTORY_SUMMARY_PROMPT.template),
        HumanMessage(content=payload),
    ]

    for attempt in range(attempts):
        started = time.monotonic()
        raw = None
        summary = None
        try:
            async with asyncio.timeout(timeout_seconds):
                raw = await model.ainvoke(messages)
            summary = _response_text(raw)
            return summary
        except (BotoCoreError, ClientError, TimeoutError, ValueError) as error:
            logger.warning(
                "History summary attempt %s/%s failed: %s",
                attempt + 1, attempts, error,
            )
        finally:
            usage = getattr(raw, "usage_metadata", None) or {}
            try:
                logged = llm_logger(
                    node="history_summary",
                    model=summary_model_id() or "",
                    prompt_version=HISTORY_SUMMARY_PROMPT.version,
                    prompt_hash=HISTORY_SUMMARY_PROMPT.sha256,
                    input_tokens=int(usage.get("input_tokens", 0)),
                    output_tokens=int(usage.get("output_tokens", 0)),
                    latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                    status="success" if summary is not None else "failed",
                    user_id=user_id,
                )
                if inspect.isawaitable(logged):
                    await logged
            except Exception:
                logger.exception("Best-effort history-summary LLM logging failed")
    return None
