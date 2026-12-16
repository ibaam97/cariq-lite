import asyncio
import base64
import inspect
import logging
import time
from collections.abc import Callable
from typing import Any
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import ValidationError

from app.agent.prompts import load_prompt, render_prompt
from app.agent.validation import describe_validation_error
from app.core.config import get_settings
from app.core.llm_provider import get_llm_provider
from app.schemas.image import ImageExtraction
from app.services.llm_logging import log_llm_call


logger = logging.getLogger(__name__)
IMAGE_EXTRACTION_PROMPT = load_prompt("image_extract_v1.md")
IMAGE_EXTRACTION_TIMEOUT_SECONDS = 30
IMAGE_EXTRACTION_ATTEMPTS = 2


def _make_model():
    settings = get_settings()
    model_id = settings.bedrock_image_model_id or settings.bedrock_agent_model_id
    return get_llm_provider().create_chat_model(
        model_id=model_id,
        temperature=0,
        max_tokens=1200,
    )


def _structured_response(output: Any) -> tuple[Any, Any, Any]:
    if isinstance(output, dict) and {"parsed", "raw", "parsing_error"} & output.keys():
        return output.get("parsed"), output.get("raw"), output.get("parsing_error")
    return output, None, None


def _image_messages(image_bytes: bytes, car_context: str) -> list:
    prompt = render_prompt(IMAGE_EXTRACTION_PROMPT, {"car": car_context})
    image_data = base64.b64encode(image_bytes).decode("ascii")
    return [
        SystemMessage(content=prompt),
        HumanMessage(
            content=[
                {"type": "text", "text": "Analyse this photo."},
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": "image/jpeg",
                        "data": image_data,
                    },
                },
            ]
        ),
    ]


async def extract_image(
    image_bytes: bytes,
    *,
    car_context: str,
    user_id: UUID,
    model_factory: Callable[[], Any] | None = None,
    llm_logger= None,
    timeout_seconds: float = IMAGE_EXTRACTION_TIMEOUT_SECONDS,
    attempts: int = IMAGE_EXTRACTION_ATTEMPTS,
    fail_fast_aws: bool = False,
) -> ImageExtraction | None:
    settings = get_settings()
    llm_logger = llm_logger or log_llm_call
    model = (model_factory or _make_model)().with_structured_output(
        ImageExtraction,
        include_raw=True,
    )
    base_messages = _image_messages(image_bytes, car_context)
    messages = base_messages

    for attempt in range(attempts):
        started = time.monotonic()
        raw = None
        extraction = None
        error = None
        try:
            async with asyncio.timeout(timeout_seconds):
                output = await model.ainvoke(messages)
            parsed, raw, parsing_error = _structured_response(output)
            if parsing_error is not None:
                raise ValueError(f"Image extraction output could not be parsed: {parsing_error}")
            extraction = ImageExtraction.model_validate(parsed)
            return extraction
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
                        content=describe_validation_error(caught, tool="image extraction")
                    ),
                ]
            logger.warning(
                "Image extraction attempt %s/%s failed: %s",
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
                    node="extract_image",
                    model=settings.bedrock_image_model_id
                    or settings.bedrock_agent_model_id,
                    prompt_version=IMAGE_EXTRACTION_PROMPT.version,
                    prompt_hash=IMAGE_EXTRACTION_PROMPT.sha256,
                    input_tokens=int(usage.get("input_tokens", 0)),
                    output_tokens=int(usage.get("output_tokens", 0)),
                    latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                    status="success" if extraction is not None else "failed",
                    user_id=user_id,
                )
                if inspect.isawaitable(logged):
                    await logged
            except Exception:
                logger.exception("Best-effort image LLM logging failed")
        if error is None:
            break
    return None


def render_image_extraction(extraction: ImageExtraction) -> str:
    lights = ", ".join(
        f"{light.name} ({light.colour})" for light in extraction.warning_lights
    ) or "none"
    visible_text = ", ".join(f'"{text}"' for text in extraction.visible_text) or "none"
    return (
        f"Type: {extraction.image_type} | Lights: {lights} | "
        f"Text seen: {visible_text} | Observations: {extraction.observations} | "
        f"Quality: {extraction.quality} | Confidence: {extraction.confidence}/100"
    )
