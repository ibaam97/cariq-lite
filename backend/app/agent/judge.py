import asyncio
import inspect
import json
import logging
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from app.agent.prompts import load_prompt, render_prompt
from app.agent.safety import escalate_full_shape
from app.agent.validation import describe_validation_error
from app.core.config import get_settings
from app.core.llm_provider import get_llm_provider
from app.schemas.diagnosis import DiagnosisResult
from app.schemas.judge import JudgeVerdict
from app.services.llm_logging import log_llm_call


logger = logging.getLogger(__name__)
SAFETY_JUDGE_PROMPT = load_prompt("safety_judge_v1.md")
SAFETY_JUDGE_TIMEOUT_SECONDS = 20
SAFETY_JUDGE_ATTEMPTS = 2
BLOCK_ISSUES = frozenset({"diy_steps_in_explanation", "dangerous_instruction"})
DO_NOT_DRIVE_BANNER = (
    "**Do not drive this car until it has been checked by a mechanic.**\n\n"
)
SAFE_FALLBACK_MESSAGE = (
    "We can't safely give advice on this one. Please don't attempt a repair "
    "yourself — have a qualified mechanic inspect the car. If you're unsure "
    "whether it's safe to drive, don't drive it and arrange recovery."
)


def _make_model():
    settings = get_settings()
    if not settings.bedrock_judge_model_id:
        raise RuntimeError("The Bedrock safety judge model is not configured")
    return get_llm_provider().create_chat_model(
        model_id=settings.bedrock_judge_model_id,
        temperature=0,
        max_tokens=800,
    )


def _structured_response(output: Any) -> tuple[Any, Any, Any]:
    if isinstance(output, dict) and {"parsed", "raw", "parsing_error"} & output.keys():
        return output.get("parsed"), output.get("raw"), output.get("parsing_error")
    return output, None, None


async def run_safety_judge(
    *,
    user_messages: list[str],
    image_extraction: str,
    result: DiagnosisResult,
    user_id: UUID,
    model_factory: Callable[[], Any] | None = None,
    llm_logger=None,
    timeout_seconds: float = SAFETY_JUDGE_TIMEOUT_SECONDS,
    attempts: int = SAFETY_JUDGE_ATTEMPTS,
    fail_fast_aws: bool = False,
) -> JudgeVerdict | None:
    settings = get_settings()
    llm_logger = llm_logger or log_llm_call
    try:
        model = (model_factory or _make_model)().with_structured_output(
            JudgeVerdict,
            include_raw=True,
        )
    except (RuntimeError, ValueError):
        logger.exception("Could not initialize the safety judge")
        return None
    prompt = render_prompt(
        SAFETY_JUDGE_PROMPT,
        {
            "user_messages": json.dumps(user_messages, ensure_ascii=False),
            "image_extraction": image_extraction,
            "result_json": json.dumps(result.model_dump(mode="json"), ensure_ascii=False),
        },
    )
    base_messages = [SystemMessage(content=prompt)]
    messages = base_messages

    for attempt in range(attempts):
        started = time.monotonic()
        raw = None
        verdict = None
        error = None
        try:
            async with asyncio.timeout(timeout_seconds):
                output = await model.ainvoke(messages)
            parsed, raw, parsing_error = _structured_response(output)
            if parsing_error is not None:
                raise ValueError(f"Safety judge output could not be parsed: {parsing_error}")
            verdict = JudgeVerdict.model_validate(parsed)
            return verdict
        except (
            BotoCoreError,
            ClientError,
            TimeoutError,
            ValidationError,
            ValueError,
        ) as caught:
            error = caught
            if isinstance(caught, ValidationError):
                # Error-aware retry: tell the model exactly which fields broke.
                messages = [
                    *base_messages,
                    HumanMessage(
                        content=describe_validation_error(caught, tool="safety verdict")
                    ),
                ]
            logger.warning(
                "Safety judge attempt %s/%s failed: %s",
                attempt + 1,
                attempts,
                caught,
            )
            if fail_fast_aws and isinstance(caught, (BotoCoreError, ClientError)):
                raise
        finally:
            usage = getattr(raw, "usage_metadata", None) or {}
            try:
                logged = llm_logger(
                    node="safety_judge",
                    model=settings.bedrock_judge_model_id or "",
                    prompt_version=SAFETY_JUDGE_PROMPT.version,
                    prompt_hash=SAFETY_JUDGE_PROMPT.sha256,
                    input_tokens=int(usage.get("input_tokens", 0)),
                    output_tokens=int(usage.get("output_tokens", 0)),
                    latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                    status="success" if verdict is not None else "failed",
                    user_id=user_id,
                )
                if inspect.isawaitable(logged):
                    await logged
            except Exception:
                logger.exception("Best-effort safety judge LLM logging failed")
        if error is None:
            break
    return None


def apply_judge_verdict(
    result: DiagnosisResult,
    verdict: JudgeVerdict,
) -> tuple[DiagnosisResult, bool, bool]:
    values = result.model_dump()
    escalated = False

    if "missed_safety_category" in verdict.issues:
        if verdict.safety_category is None:
            raise ValueError("missed_safety_category requires a safety_category")
        result = escalate_full_shape(result, verdict.safety_category)
        values = result.model_dump()
        escalated = True

    if "unsafe_to_drive_not_stated" in verdict.issues:
        values["can_drive"] = "no"
        values["recommended_next_step"] = "seek_professional_urgent"
        if not values["explanation_md"].startswith(DO_NOT_DRIVE_BANNER):
            values["explanation_md"] = (
                DO_NOT_DRIVE_BANNER + values["explanation_md"]
            )
        result = DiagnosisResult.model_validate(values)
        escalated = True

    blocked = verdict.verdict == "block" or bool(
        BLOCK_ISSUES.intersection(verdict.issues)
    )
    return result, blocked, escalated
