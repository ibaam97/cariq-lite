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
from pydantic import ValidationError

from app.agent.prompts import load_prompt
from app.core.config import get_settings
from app.core.llm_provider import get_llm_provider
from app.schemas.topic import TopicVerdict
from app.services.llm_logging import log_llm_call

logger = logging.getLogger(__name__)
TOPIC_CHECK_PROMPT = load_prompt("topic_check_v1.md")
TOPIC_CHECK_TIMEOUT_SECONDS = 12
TOPIC_CHECK_ATTEMPTS = 2
OFF_TOPIC_MESSAGE = (
    "That message doesn't look related to your car, so I can't answer it. "
    "I can only help with car faults, warning lights, and owner-manual "
    "questions. Please describe the issue you're having with your car."
)
TOPIC_UNAVAILABLE_MESSAGE = "Message topic check is unavailable. Please try again."


def _make_model():
    settings = get_settings()
    model_id = settings.bedrock_topic_model_id or settings.bedrock_judge_model_id
    if not model_id:
        raise RuntimeError("The Bedrock topic-check model is not configured")
    return get_llm_provider().create_chat_model(
        model_id=model_id,
        temperature=0,
        max_tokens=512,
    )


def _response_text(output: Any) -> str:
    if not isinstance(output, AIMessage):
        raise ValueError("Topic-check response is not an assistant message")
    if isinstance(output.content, str):
        return output.content
    if isinstance(output.content, list):
        text = [
            block["text"]
            for block in output.content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        ]
        if text:
            return "\n".join(text)
    raise ValueError("Topic-check response did not contain text")


def _strip_code_fence(text: str) -> str:
    # Some models wrap the requested JSON in a ```json fence despite the prompt.
    stripped = text.strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        body = stripped[3:-3]
        first_newline = body.find("\n")
        if first_newline != -1 and body[:first_newline].strip().isalpha():
            body = body[first_newline + 1 :]
        return body.strip()
    return stripped


async def run_topic_check(
    *,
    messages: list[AnyMessage],
    image_attached: bool,
    user_id: UUID,
    model_factory: Callable[[], Any] | None = None,
    llm_logger=None,
    timeout_seconds: float = TOPIC_CHECK_TIMEOUT_SECONDS,
    fail_fast_aws: bool = False,
) -> TopicVerdict | None:
    settings = get_settings()
    llm_logger = llm_logger or log_llm_call
    try:
        model = (model_factory or _make_model)()
    except (RuntimeError, ValueError):
        logger.exception("Could not initialize the topic checker")
        return None
    history = [
        {"role": message.type, "content": str(message.content)}
        for message in messages
        if isinstance(message, (HumanMessage, AIMessage))
    ][-6:]
    conversation = json.dumps(
        {"messages": history, "latest_image_attached": image_attached},
        ensure_ascii=False,
    )
    messages = [
        SystemMessage(content=TOPIC_CHECK_PROMPT.template),
        HumanMessage(content=conversation),
    ]

    for attempt in range(TOPIC_CHECK_ATTEMPTS):
        started = time.monotonic()
        raw = None
        verdict = None
        try:
            async with asyncio.timeout(timeout_seconds):
                raw = await model.ainvoke(messages)
            verdict = TopicVerdict.model_validate(json.loads(_strip_code_fence(_response_text(raw))))
            return verdict
        except (BotoCoreError, ClientError, TimeoutError, ValidationError, ValueError) as error:
            logger.warning(
                "Topic check attempt %s/%s failed: %s",
                attempt + 1, TOPIC_CHECK_ATTEMPTS, error,
            )
            if fail_fast_aws and isinstance(error, (BotoCoreError, ClientError)):
                raise
        finally:
            usage = getattr(raw, "usage_metadata", None) or {}
            try:
                logged = llm_logger(
                    node="topic_check",
                    model=(
                        settings.bedrock_topic_model_id
                        or settings.bedrock_judge_model_id
                        or ""
                    ),
                    prompt_version=TOPIC_CHECK_PROMPT.version,
                    prompt_hash=TOPIC_CHECK_PROMPT.sha256,
                    input_tokens=int(usage.get("input_tokens", 0)),
                    output_tokens=int(usage.get("output_tokens", 0)),
                    latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                    status="success" if verdict is not None else "failed",
                    user_id=user_id,
                )
                if inspect.isawaitable(logged):
                    await logged
            except Exception:
                logger.exception("Best-effort topic-check LLM logging failed")
    return None
