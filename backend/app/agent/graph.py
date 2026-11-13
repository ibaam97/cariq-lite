import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal, TypedDict
from uuid import UUID

from langchain_aws import ChatBedrockConverse
from langchain_core.messages import AIMessage, AnyMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from pydantic import BaseModel, ValidationError

from app.agent.prompts import DIAGNOSIS_PROMPT, render_prompt
from app.agent.retrieval import SourceChunk, search_manual
from app.core.config import get_settings
from app.schemas.diagnosis import AskUser, DiagnosisResult, SearchManual

logger = logging.getLogger(__name__)
MAX_STEPS = 5
MAX_RETRIEVAL_CALLS = 3


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    steps: int
    sources: dict[str, SourceChunk]
    retrieval_calls: int
    validation_retries: int
    force_submit: bool
    outcome: Literal["question", "result", "failed"] | None
    question: str | None
    result: DiagnosisResult | None
    origin: Literal["model", "step_forced", "turn_forced"] | None
    review_reasons: list[str]


Retriever = Callable[..., Awaitable[list[SourceChunk]]]
ModelFactory = Callable[[], object]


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
    return ChatBedrockConverse(
        model=settings.bedrock_agent_model_id,
        region_name=settings.aws_region,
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


def _format_validation_error(error: ValidationError) -> str:
    return f"DiagnosisResult validation failed. Correct the result and retry:\n{error}"


def _source_text(source_id: str, chunk: SourceChunk) -> str:
    page = f", p.{chunk.page}" if chunk.page is not None else ""
    return f"[{source_id}] ({chunk.filename}{page}) {chunk.text[:1200]}"


def build_graph(
    model_factory: ModelFactory | None = None,
    retriever: Retriever = search_manual,
):
    model = (model_factory or _make_model)()

    async def extract_image(_: AgentState) -> dict:
        return {}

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
        prompt = render_prompt(
            DIAGNOSIS_PROMPT,
            {
                "car": str(configurable.get("car_context", "Vehicle details unavailable.")),
                "manual_status": str(
                    configurable.get("manual_status", "Manual status unavailable.")
                ),
                "image_extraction": "No image was supplied in this stage.",
                "turn_info": str(configurable.get("turn_info", "Text-only chat.")),
            },
        )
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
                        prompt_version=DIAGNOSIS_PROMPT.version,
                        prompt_hash=DIAGNOSIS_PROMPT.sha256,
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
                elif name == "ask_user":
                    raise ValueError(
                        "ask_user is terminal and can only be used as the winning "
                        "tool call for this response."
                    )
                elif name == "submit_diagnosis":
                    raise ValueError(
                        "submit_diagnosis is terminal and can only be used as the "
                        "winning tool call for this response."
                    )
                else:
                    raise ValueError(f"Unknown tool name: {name}")
            except Exception as error:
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
        winner = _terminal_call(calls)
        if winner is None or winner.get("name") != "ask_user":
            return {"outcome": "failed"}
        try:
            request = AskUser.model_validate(winner.get("args") or {})
        except ValidationError as error:
            messages = [
                ToolMessage(
                    content=f"Tool error: {error}",
                    tool_call_id=call.get("id"),
                    status="error",
                )
                for call in calls
            ]
            return {"messages": messages, "outcome": "failed"}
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
        }

    async def validate(state: AgentState) -> dict:
        calls = _tool_calls(state)
        winner = _terminal_call(calls)
        if winner is None or winner.get("name") != "submit_diagnosis":
            return {"outcome": "failed"}
        try:
            result = DiagnosisResult.model_validate(winner.get("args") or {})
        except ValidationError as error:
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

    async def route_after_validation(state: AgentState) -> str:
        if state.get("outcome") == "failed":
            return "fail"
        if state.get("result") is not None:
            return "finalize"
        if state.get("steps", 0) >= MAX_STEPS:
            return "fail"
        return "agent"

    async def finalize(state: AgentState) -> dict:
        result = state["result"]
        reasons = list(state.get("review_reasons", []))
        origin = state.get("origin")
        if origin in {"step_forced", "turn_forced"} and origin not in reasons:
            reasons.append(origin)
        if not state.get("sources") and "no_sources" not in reasons:
            reasons.append("no_sources")
        if result.confidence < 40 and "low_confidence" not in reasons:
            reasons.append("low_confidence")
        return {"outcome": "result", "review_reasons": reasons}

    async def fail(_: AgentState) -> dict:
        return {"outcome": "failed"}

    workflow = StateGraph(AgentState)
    workflow.add_node("extract_image", extract_image)
    workflow.add_node("agent", agent)
    workflow.add_node("tools", tools)
    workflow.add_node("finish_question", finish_question)
    workflow.add_node("validate", validate)
    workflow.add_node("finalize", finalize)
    workflow.add_node("fail", fail)
    workflow.add_edge(START, "extract_image")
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
    workflow.add_edge("finish_question", END)
    workflow.add_conditional_edges(
        "validate",
        route_after_validation,
        {"finalize": "finalize", "agent": "agent", "fail": "fail"},
    )
    workflow.add_edge("finalize", END)
    workflow.add_edge("fail", END)
    return workflow.compile()
