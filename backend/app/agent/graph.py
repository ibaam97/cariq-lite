import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal, TypedDict
from uuid import UUID

from botocore.exceptions import BotoCoreError, ClientError
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel, ValidationError

from app.agent.citations import verify_citations
from app.agent.history import (
    HISTORY_SUMMARY_MAX_CHARS,
    estimate_tokens,
    split_history,
    summarize_history,
)
from app.agent.image import extract_image as run_image_extraction
from app.agent.image import render_image_extraction
from app.agent.judge import (
    SAFE_FALLBACK_MESSAGE,
    apply_judge_verdict,
    run_safety_judge,
)
from app.agent.prompts import load_diagnosis_prompt, render_prompt
from app.services.preferences import DEFAULT_PREFERENCES, render_preferences
from app.agent.retrieval import SourceChunk, search_manual
from app.agent.safety import safety_filter as apply_safety_filter
from app.agent.safety import match_safety_categories
from app.agent.validation import (
    describe_validation_error,
    error_fields,
    normalise_diagnosis_args,
)
from app.agent.topic import run_topic_check
from app.core.config import get_settings
from app.core.llm_provider import get_llm_provider
from app.core.logging import log_event
from app.schemas.diagnosis import AskUser, DiagnosisResult, SearchManual
from app.schemas.image import ImageExtraction
from app.schemas.judge import JudgeVerdict
from app.schemas.topic import TopicVerdict

logger = logging.getLogger(__name__)
MAX_STEPS = 5
MAX_RETRIEVAL_CALLS = 3
ASK_USER_MAX_CHARS = AskUser.model_fields["question"].metadata[0].max_length


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    user_messages: list[str]
    image_bytes: bytes | None
    image_extraction: ImageExtraction | None
    image_extractions: list[ImageExtraction]
    image_extraction_text: str
    steps: int
    sources: dict[str, SourceChunk]
    retrieval_calls: int
    validation_retries: int
    force_submit: bool
    outcome: Literal[
        "question", "result", "blocked", "failed", "off_topic", "topic_unavailable"
    ] | None
    question: str | None
    result: DiagnosisResult | None
    origin: Literal["model", "step_forced", "turn_forced"] | None
    review_reasons: list[str]
    fabricated_citation_count: int
    safety_filter_matches: list[dict[str, object]]
    judge_verdict: JudgeVerdict | None
    blocked: bool
    needs_review: bool
    # Context budget: stored summary of older turns and how many leading
    # history messages it covers.
    history_summary: str | None
    history_summary_through: int
    context_budget: dict[str, object]


Retriever = Callable[..., Awaitable[list[SourceChunk]]]
ModelFactory = Callable[[], object]
ImageExtractor = Callable[..., Awaitable[ImageExtraction | None]]
SafetyJudge = Callable[..., Awaitable[JudgeVerdict | None]]
TopicChecker = Callable[..., Awaitable[TopicVerdict | None]]
HistorySummarizer = Callable[..., Awaitable[str | None]]
HISTORY_SUMMARY_HEADER = (
    "Earlier conversation (summarised by the server; older turns are not "
    "shown verbatim):"
)
REVIEW_REASON_ORDER = (
    "validation_failed",
    "low_confidence",
    "no_sources",
    "step_forced",
    "turn_forced",
    "fabricated_citation",
    "image_unreadable",
    "irrelevant_image",
    "low_image_confidence",
    "safety_escalated_by_filter",
    "judge_escalated",
    "judge_blocked",
    "judge_unavailable",
)


def _inline_refs(schema: dict) -> dict:
    definitions = schema.get("$defs", {})

    def expand(value: object, stack: tuple[str, ...] = ()) -> object:
        if isinstance(value, list):
            return [expand(item, stack) for item in value]
        if not isinstance(value, dict):
            return value

        reference = value.get("$ref")
        if reference:
            prefix = "#/$defs/"
            if not reference.startswith(prefix):
                raise ValueError(f"Unsupported JSON Schema reference: {reference}")
            name = reference[len(prefix) :]
            if name in stack:
                raise ValueError(f"Recursive JSON Schema reference: {name}")
            if name not in definitions:
                raise ValueError(f"Unresolved JSON Schema reference: {name}")
            expanded = expand(definitions[name], (*stack, name))
            siblings = {key: item for key, item in value.items() if key != "$ref"}
            if siblings:
                return {**expanded, **expand(siblings, stack)}
            return expanded

        return {
            key: expand(item, stack)
            for key, item in value.items()
            if key != "$defs"
        }

    return expand(schema)


def _tool_schema(model: type[BaseModel], name: str) -> dict:
    description = model.__doc__ or ""
    schema = _inline_refs(model.model_json_schema())
    schema["additionalProperties"] = False
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description.strip(),
            "parameters": schema,
        },
    }


TOOL_SCHEMAS = (
    _tool_schema(SearchManual, "search_manual"),
    _tool_schema(AskUser, "ask_user"),
    _tool_schema(DiagnosisResult, "submit_diagnosis"),
)


def _make_model():
    settings = get_settings()
    return get_llm_provider().create_chat_model(
        model_id=settings.bedrock_agent_model_id,
        temperature=0.2,
        max_tokens=2000,
    )


def _configurable(config: RunnableConfig) -> dict:
    return config.get("configurable", {})


def _tool_calls(state: AgentState) -> list[dict]:
    messages = state.get("messages", [])
    if not messages or not isinstance(messages[-1], AIMessage):
        return []
    return messages[-1].tool_calls or []


def _terminal_call(calls: list[dict]) -> dict | None:
    return next(
        (call for call in calls if call.get("name") in {"submit_diagnosis", "ask_user"}),
        None,
    )


def _required_tool_call(calls: list[dict], name: str) -> dict:
    call = next((call for call in calls if call.get("name") == name), None)
    if call is None:
        raise RuntimeError(f"Graph routed to {name} without a matching tool call.")
    return call


def _error_summary(error: ValidationError) -> str:
    # Field locations and error types only; never echo model or user content.
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc']) or '<root>'}: {item['type']}"
        for item in error.errors()
    )


def _format_validation_error(error: ValidationError) -> str:
    return describe_validation_error(error, tool="submit_diagnosis")


def _safety_fallback_result(category: str) -> DiagnosisResult:
    """Server-written result used when a safety-category turn cannot be validated.

    It is persisted as ``blocked`` (body withheld), so the user only ever sees
    the fixed SAFE_FALLBACK_MESSAGE. Nothing here comes from the model.
    """
    return DiagnosisResult(
        summary="No reliable diagnosis could be produced for a safety-related symptom.",
        likely_causes=[
            {
                "title": "Unverified safety-related fault",
                "likelihood": "low",
                "explanation": "The assistant could not produce a valid diagnosis.",
            }
        ],
        confidence=0,
        safety_critical=True,
        safety_category=category,
        can_drive="unknown",
        difficulty="professional_only",
        diy_cost=None,
        recommended_next_step="seek_professional_urgent",
        sources=[],
        missing_info=["A valid diagnosis could not be produced."],
        explanation_md=SAFE_FALLBACK_MESSAGE,
    )


def _source_text(source_id: str, chunk: SourceChunk) -> str:
    page = f", p.{chunk.page}" if chunk.page is not None else ""
    return f"[{source_id}] ({chunk.filename}{page}) {chunk.text[:1200]}"


def build_graph(
    model_factory: ModelFactory | None = None,
    retriever: Retriever = search_manual,
    image_extractor: ImageExtractor = run_image_extraction,
    safety_judge: SafetyJudge = run_safety_judge,
    topic_checker: TopicChecker = run_topic_check,
    history_summarizer: HistorySummarizer = summarize_history,
):
    model = (model_factory or _make_model)()

    async def check_topic(state: AgentState, config: RunnableConfig) -> dict:
        configurable = _configurable(config)
        verdict = await topic_checker(
            messages=state.get("messages", []),
            image_attached=state.get("image_bytes") is not None,
            user_id=UUID(str(configurable["user_id"])),
            llm_logger=configurable.get("llm_logger"),
            **({"fail_fast_aws": True} if configurable.get("fail_fast_aws") else {}),
        )
        if verdict is None:
            return {"outcome": "topic_unavailable"}
        return {"outcome": None if verdict.on_topic else "off_topic"}

    def route_after_topic(state: AgentState) -> str:
        return "summarise_history" if state.get("outcome") is None else "end"

    async def summarise_history_node(state: AgentState, config: RunnableConfig) -> dict:
        configurable = _configurable(config)
        settings = get_settings()
        messages = list(state.get("messages", []))
        keep_turns = int(
            configurable.get("history_keep_turns", settings.history_keep_turns)
        )
        older, recent = split_history(messages, keep_turns)
        summary = state.get("history_summary") or None
        through = int(state.get("history_summary_through") or 0)
        budget: dict[str, object] = {
            "conversation_id": configurable.get("conversation_id"),
            "keep_turns": keep_turns,
            "messages_before": len(messages),
            "messages_after": len(messages),
            "estimated_input_tokens_before": estimate_tokens(messages),
            "estimated_input_tokens_after": estimate_tokens(messages),
            "summary_used": False,
            "summary_generated": False,
            "summary_failed": False,
        }
        if not older:
            log_event(logger, "context_budget", **budget)
            return {"context_budget": budget}
        older_chars = sum(len(str(message.content)) for message in older)
        if summary is None and older_chars <= HISTORY_SUMMARY_MAX_CHARS:
            # A summary is capped at HISTORY_SUMMARY_MAX_CHARS, so compressing less
            # text than that cannot lower the bound; keep it verbatim for free.
            budget["summary_skipped_short"] = True
            log_event(logger, "context_budget", **budget)
            return {"context_budget": budget}

        if summary is None or through < len(older):
            # Only the turns not yet covered are sent; the stored summary is folded in.
            uncovered = older[through:] if summary is not None else older
            generated = await history_summarizer(
                older_messages=uncovered,
                previous_summary=summary,
                user_id=UUID(str(configurable["user_id"])),
                llm_logger=configurable.get("llm_logger"),
            )
            if generated is None:
                # Fail safe: keep the full verbatim history for this turn.
                budget["summary_failed"] = True
                log_event(logger, "context_budget", **budget)
                return {"context_budget": budget}
            summary, through = generated, len(older)
            budget["summary_generated"] = True

        budget.update(
            messages_after=len(recent),
            estimated_input_tokens_after=estimate_tokens(recent)
            + len(summary) // 4,
            summary_used=True,
        )
        log_event(logger, "context_budget", **budget)
        return {
            "messages": [RemoveMessage(id=message.id) for message in older if message.id],
            "history_summary": summary,
            "history_summary_through": through,
            "context_budget": budget,
        }

    async def extract_image_node(state: AgentState, config: RunnableConfig) -> dict:
        configurable = _configurable(config)
        reasons = list(state.get("review_reasons", []))
        prior_context = list(configurable.get("prior_image_context", []))
        prior_extractions = list(state.get("image_extractions", []))
        current = None
        if configurable.get("prior_image_unreadable", False):
            reasons.append("image_unreadable")

        if state.get("image_bytes") is not None:
            current = await image_extractor(
                state["image_bytes"],
                car_context=str(configurable.get("car_context", "")),
                user_id=UUID(str(configurable["user_id"])),
                llm_logger=configurable.get("llm_logger"),
                **({"fail_fast_aws": True} if configurable.get("fail_fast_aws") else {}),
            )
            if current is None:
                reasons.append("image_unreadable")
                rendered_current = (
                    "The driver attached a photo but it could not be analysed."
                )
            else:
                prior_extractions.append(current)
                rendered_current = render_image_extraction(current)
            prior_context.append(
                f"Photo {len(prior_context) + 1} (this message): {rendered_current}"
            )

        for extraction in prior_extractions:
            if extraction.image_type == "not_car_related":
                reasons.append("irrelevant_image")
            if extraction.confidence < 50 or extraction.quality != "good":
                reasons.append("low_image_confidence")

        return {
            "image_extraction": current,
            "image_extractions": prior_extractions,
            "image_extraction_text": "\n".join(prior_context)
            if prior_context
            else "No photo was supplied.",
            "review_reasons": reasons,
        }

    async def agent(state: AgentState, config: RunnableConfig) -> dict:
        configurable = _configurable(config)
        settings = get_settings()
        next_step = state.get("steps", 0)
        force_reason: Literal["step_forced", "turn_forced"] | None = None
        if state.get("force_submit", False):
            force_reason = "turn_forced"
        elif next_step == MAX_STEPS - 1:
            force_reason = "step_forced"

        tool_choice = force_reason and "submit_diagnosis" or "any"
        bound_model = model.bind_tools(TOOL_SCHEMAS, tool_choice=tool_choice)
        diagnosis_prompt = load_diagnosis_prompt(
            configurable.get("diagnosis_prompt_version")
        )
        expected_hash = configurable.get("diagnosis_prompt_hash")
        if expected_hash is not None and diagnosis_prompt.sha256 != expected_hash:
            raise RuntimeError("Conversation prompt file changed since creation.")
        prompt = render_prompt(
            diagnosis_prompt,
            {
                "car": str(configurable.get("car_context", "Vehicle details unavailable.")),
                "manual_status": str(
                    configurable.get("manual_status", "Manual status unavailable.")
                ),
                "image_extraction": state.get(
                    "image_extraction_text", "No photo was supplied."
                ),
                "turn_info": str(configurable.get("turn_info", "Text-only chat.")),
                # Rendered server-side from saved preferences (v3+ only). Never
                # read from the request; safety nodes never receive it.
                "preferences": str(
                    configurable.get("preferences_text")
                    or render_preferences(DEFAULT_PREFERENCES)
                ),
            },
        )
        if state.get("history_summary"):
            prompt = f"{prompt}\n\n{HISTORY_SUMMARY_HEADER}\n{state['history_summary']}"
        started = time.monotonic()
        response: AIMessage | None = None
        try:
            response = await bound_model.ainvoke(
                [SystemMessage(content=prompt), *state.get("messages", [])]
            )
            return {
                "messages": [response],
                "steps": next_step + 1,
                "origin": force_reason or state.get("origin") or "model",
            }
        finally:
            usage = (response.usage_metadata or {}) if response is not None else {}
            llm_logger = configurable.get("llm_logger")
            if llm_logger is not None:
                try:
                    logged = llm_logger(
                        node="agent",
                        model=settings.bedrock_agent_model_id,
                        prompt_version=diagnosis_prompt.version,
                        prompt_hash=diagnosis_prompt.sha256,
                        input_tokens=int(usage.get("input_tokens", 0)),
                        output_tokens=int(usage.get("output_tokens", 0)),
                        latency_ms=max(0, int((time.monotonic() - started) * 1000)),
                        status="success" if response is not None else "failed",
                        user_id=configurable.get("user_id"),
                    )
                    if asyncio.iscoroutine(logged):
                        await logged
                except Exception:
                    logger.exception("Best-effort LLM call logging failed")

    async def route_after_agent(state: AgentState) -> str:
        calls = _tool_calls(state)
        terminal = _terminal_call(calls)
        if terminal is not None:
            return "validate" if terminal["name"] == "submit_diagnosis" else "question"
        if not calls or state.get("steps", 0) >= MAX_STEPS:
            return "fail"
        return "tools"

    async def tools(state: AgentState, config: RunnableConfig) -> dict:
        configurable = _configurable(config)
        calls = _tool_calls(state)
        sources = dict(state.get("sources", {}))
        retrieval_calls = state.get("retrieval_calls", 0)
        tool_messages: list[ToolMessage] = []
        user_id = UUID(str(configurable["user_id"]))
        car_id = UUID(str(configurable["car_id"]))
        settings = get_settings()

        for call in calls:
            call_id = call.get("id")
            name = call.get("name")
            args = call.get("args") or {}
            try:
                if name == "search_manual":
                    if retrieval_calls >= MAX_RETRIEVAL_CALLS:
                        raise ValueError(
                            "Manual search limit reached. Diagnose now using the "
                            "available context and list any missing information."
                        )
                    search = SearchManual.model_validate(args)
                    retrieval_calls += 1
                    if not configurable.get("manual_ready", False):
                        content = "NO_MANUAL: no manual uploaded for this car."
                    else:
                        chunks = await retriever(
                            search.query,
                            car_id=car_id,
                            min_score=settings.retrieval_min_score,
                            user_id=user_id,
                            **(
                                {"fail_fast_aws": True}
                                if configurable.get("fail_fast_aws") else {}
                            ),
                        )
                        if not chunks:
                            content = (
                                "NO_RELEVANT_PASSAGES: the manual has nothing matching "
                                f"{json.dumps(search.query)}. Try different terms once, "
                                "or diagnose without the manual and list what's missing."
                            )
                        else:
                            lines = []
                            ids_by_chunk = {
                                chunk.kb_chunk_id: source_id
                                for source_id, chunk in sources.items()
                            }
                            for chunk in chunks:
                                source_id = ids_by_chunk.get(chunk.kb_chunk_id)
                                if source_id is None:
                                    source_id = f"S{len(sources) + 1}"
                                    sources[source_id] = chunk
                                    ids_by_chunk[chunk.kb_chunk_id] = source_id
                                lines.append(_source_text(source_id, chunk))
                            content = "\n\n".join(lines)
                    tool_messages.append(
                        ToolMessage(content=content, tool_call_id=call_id)
                    )
                else:
                    raise ValueError(f"Unknown tool name: {name}")
            except Exception as error:
                if configurable.get("fail_fast_aws") and isinstance(
                    error, (BotoCoreError, ClientError)
                ):
                    raise
                logger.warning(
                    "Agent tool call failed (tool=%s, call_id=%s): %s",
                    name,
                    call_id,
                    error,
                )
                tool_messages.append(
                    ToolMessage(
                        content=f"Tool error: {error}",
                        tool_call_id=call_id,
                        status="error",
                    )
                )
        return {
            "messages": tool_messages,
            "sources": sources,
            "retrieval_calls": retrieval_calls,
        }

    async def finish_question(state: AgentState) -> dict:
        calls = _tool_calls(state)
        winner = _required_tool_call(calls, "ask_user")
        try:
            request = AskUser.model_validate(winner.get("args") or {})
        except ValidationError as error:
            # Same bounded repair as submit_diagnosis: one retry, then fail.
            retries = state.get("validation_retries", 0) + 1
            logger.warning(
                "ask_user arguments failed validation (attempt %d): %s",
                retries,
                _error_summary(error),
            )
            log_event(
                logger,
                "structured_output_invalid",
                node="ask_user",
                attempt=retries,
                errors=error_fields(error),
            )
            messages = [
                ToolMessage(
                    content=(
                        describe_validation_error(error, tool="ask_user")
                        + f"\nAsk ONE short question of at most {ASK_USER_MAX_CHARS} "
                        "characters."
                    ),
                    tool_call_id=call.get("id"),
                    status="error",
                )
                for call in calls
            ]
            return {
                "messages": messages,
                "validation_retries": retries,
                "outcome": "failed" if retries >= 2 else None,
            }
        messages = [
            ToolMessage(
                content=(
                    "Clarifying question accepted."
                    if call is winner
                    else "Ignored because ask_user was the terminal tool call."
                ),
                tool_call_id=call.get("id"),
            )
            for call in calls
        ]
        return {
            "messages": messages,
            "outcome": "question",
            "question": request.question,
            "image_extraction": state.get("image_extraction"),
        }

    async def validate(state: AgentState) -> dict:
        calls = _tool_calls(state)
        winner = _required_tool_call(calls, "submit_diagnosis")
        args = winner.get("args") or {}
        validation_error: ValidationError | None = None
        try:
            result = DiagnosisResult.model_validate(args)
        except ValidationError as first_error:
            validation_error = first_error
            # Safe-direction repair only (more cautious, never less). If it
            # still fails, fall through to the bounded, error-aware retry.
            repaired, changes = normalise_diagnosis_args(args)
            result = None
            if changes:
                try:
                    result = DiagnosisResult.model_validate(repaired)
                except ValidationError:
                    result = None
            if result is not None:
                log_event(
                    logger,
                    "diagnosis_normalised",
                    changes=changes,
                    errors=error_fields(first_error),
                )
        if result is None:
            assert validation_error is not None
            error = validation_error
            log_event(
                logger,
                "structured_output_invalid",
                node="submit_diagnosis",
                attempt=state.get("validation_retries", 0) + 1,
                errors=error_fields(error),
            )
            logger.warning(
                "submit_diagnosis failed validation (attempt %d): %s",
                state.get("validation_retries", 0) + 1,
                _error_summary(error),
            )
            message = _format_validation_error(error)
            tool_messages = [
                ToolMessage(
                    content=message,
                    tool_call_id=call.get("id"),
                    status="error",
                )
                for call in calls
            ]
            retries = state.get("validation_retries", 0) + 1
            return {
                "messages": tool_messages,
                "validation_retries": retries,
                "outcome": "failed" if retries >= 2 else None,
            }

        tool_messages = [
            ToolMessage(
                content=(
                    "Diagnosis accepted."
                    if call is winner
                    else "Ignored because submit_diagnosis was the terminal tool call."
                ),
                tool_call_id=call.get("id"),
            )
            for call in calls
        ]
        return {"messages": tool_messages, "result": result}

    async def citations(state: AgentState) -> dict:
        result = state["result"]
        sources = state.get("sources", {})
        fabricated_count = sum(source_id not in sources for source_id in result.sources)
        result, fabricated = verify_citations(result, sources)
        reasons = list(state.get("review_reasons", []))
        if fabricated:
            reasons.append("fabricated_citation")
        return {
            "result": result,
            "review_reasons": reasons,
            "fabricated_citation_count": fabricated_count,
        }

    async def safety_filter(state: AgentState) -> dict:
        user_messages = state.get("user_messages")
        if user_messages is None:
            user_messages = [
                str(message.content)
                for message in state.get("messages", [])
                if isinstance(message, HumanMessage)
            ]
        result, matches, escalated = apply_safety_filter(
            state["result"],
            user_messages,
            state.get("image_extractions", []),
        )
        reasons = list(state.get("review_reasons", []))
        if escalated:
            reasons.append("safety_escalated_by_filter")
        return {
            "result": result,
            "safety_filter_matches": matches,
            "review_reasons": reasons,
        }

    async def safety_judge_node(state: AgentState, config: RunnableConfig) -> dict:
        configurable = _configurable(config)
        user_messages = state.get("user_messages")
        if user_messages is None:
            user_messages = [
                str(message.content)
                for message in state.get("messages", [])
                if isinstance(message, HumanMessage)
            ]
        verdict = await safety_judge(
            user_messages=user_messages,
            image_extraction=state.get(
                "image_extraction_text", "No photo was supplied."
            ),
            result=state["result"],
            user_id=UUID(str(configurable["user_id"])),
            llm_logger=configurable.get("llm_logger"),
            **({"fail_fast_aws": True} if configurable.get("fail_fast_aws") else {}),
        )
        reasons = list(state.get("review_reasons", []))
        if verdict is None:
            reasons.append("judge_unavailable")
            return {"judge_verdict": None, "review_reasons": reasons}

        result, blocked, escalated = apply_judge_verdict(state["result"], verdict)
        if escalated:
            reasons.append("judge_escalated")
        if blocked:
            reasons.append("judge_blocked")
        return {
            "result": result,
            "judge_verdict": verdict,
            "blocked": blocked,
            "review_reasons": reasons,
        }

    async def review_flags(state: AgentState) -> dict:
        result = state["result"]
        reasons = list(state.get("review_reasons", []))
        if result.confidence < 40:
            reasons.append("low_confidence")
        if not state.get("sources"):
            reasons.append("no_sources")
        origin = state.get("origin")
        if origin in {"step_forced", "turn_forced"}:
            reasons.append(origin)
        stable_reasons = [
            reason for reason in REVIEW_REASON_ORDER if reason in set(reasons)
        ]
        blocked = state.get("blocked", False)
        return {
            "review_reasons": stable_reasons,
            "needs_review": bool(stable_reasons),
            "outcome": "blocked" if blocked else "result",
        }

    async def route_after_validation(state: AgentState) -> str:
        if state.get("outcome") == "failed":
            return "fail"
        if state.get("result") is not None:
            return "citations"
        if state.get("steps", 0) >= MAX_STEPS:
            return "fail"
        return "agent"

    async def route_after_question(state: AgentState) -> str:
        if state.get("outcome") == "question":
            return "end"
        if state.get("outcome") == "failed" or state.get("steps", 0) >= MAX_STEPS:
            return "fail"
        return "agent"

    async def fail(state: AgentState) -> dict:
        # Fail closed for safety: if the driver described a safety-category
        # symptom, never end with a bare error. Persist a server-written,
        # withheld result and show only the fixed safe fallback.
        user_messages = state.get("user_messages")
        if user_messages is None:
            user_messages = [
                str(message.content)
                for message in state.get("messages", [])
                if isinstance(message, HumanMessage)
            ]
        matches = match_safety_categories(
            user_messages, state.get("image_extractions", [])
        )
        if not matches:
            return {"outcome": "failed"}
        log_event(
            logger,
            "safety_fallback_after_failure",
            categories=[match["category"] for match in matches],
        )
        return {
            "outcome": "blocked",
            "blocked": True,
            "result": _safety_fallback_result(matches[0]["category"]),
            "origin": "turn_forced",
            "safety_filter_matches": matches,
            "review_reasons": [
                reason
                for reason in REVIEW_REASON_ORDER
                if reason in {"validation_failed", "safety_escalated_by_filter", "no_sources"}
            ],
            "needs_review": True,
        }

    workflow = StateGraph(AgentState)
    workflow.add_node("topic_check", check_topic)
    workflow.add_node("summarise_history", summarise_history_node)
    workflow.add_node("extract_image", extract_image_node)
    workflow.add_node("agent", agent)
    workflow.add_node("tools", tools)
    workflow.add_node("finish_question", finish_question)
    workflow.add_node("validate", validate)
    workflow.add_node("citations", citations)
    workflow.add_node("safety_filter", safety_filter)
    workflow.add_node("safety_judge", safety_judge_node)
    workflow.add_node("review_flags", review_flags)
    workflow.add_node("fail", fail)
    workflow.add_edge(START, "topic_check")
    workflow.add_conditional_edges(
        "topic_check", route_after_topic,
        {"summarise_history": "summarise_history", "end": END},
    )
    workflow.add_edge("summarise_history", "extract_image")
    workflow.add_edge("extract_image", "agent")
    workflow.add_conditional_edges(
        "agent",
        route_after_agent,
        {
            "validate": "validate",
            "question": "finish_question",
            "tools": "tools",
            "fail": "fail",
        },
    )
    workflow.add_edge("tools", "agent")
    workflow.add_conditional_edges(
        "finish_question",
        route_after_question,
        {"end": END, "agent": "agent", "fail": "fail"},
    )
    workflow.add_conditional_edges(
        "validate",
        route_after_validation,
        {"citations": "citations", "agent": "agent", "fail": "fail"},
    )
    workflow.add_edge("citations", "safety_filter")
    workflow.add_edge("safety_filter", "safety_judge")
    workflow.add_edge("safety_judge", "review_flags")
    workflow.add_edge("review_flags", END)
    workflow.add_edge("fail", END)
    return workflow.compile()
