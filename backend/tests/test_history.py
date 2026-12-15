import asyncio
import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.graph import HISTORY_SUMMARY_HEADER
from app.agent.history import (
    HISTORY_SUMMARY_PROMPT,
    split_history,
    summarize_history,
)
from tests.test_agent_graph import (
    ScriptedChatModel,
    base_config,
    build_graph,
    diagnosis_args,
    empty_retriever,
    model_factory,
)


LONG = " The noise is a metallic rattle that starts after a cold start." * 12


def history(pairs: int, *, long: bool = True) -> list:
    # Older turns must exceed the summary cap for compression to be worthwhile.
    messages = []
    for index in range(1, pairs + 1):
        detail = LONG if long else ""
        messages.append(HumanMessage(content=f"user {index}{detail}", id=f"u{index}"))
        messages.append(AIMessage(content=f"assistant {index}", id=f"a{index}"))
    messages.append(HumanMessage(content="current question", id="current"))
    return messages


def submit_response():
    return AIMessage(
        content="",
        tool_calls=[{"id": "call-1", "name": "submit_diagnosis", "args": diagnosis_args()}],
    )


class CapturingModel(ScriptedChatModel):
    def __init__(self, responses):
        super().__init__(responses)
        self.prompts = []

    async def ainvoke(self, messages):
        self.prompts.append(messages)
        return await super().ainvoke(messages)


def test_split_history_keeps_recent_pairs_and_current_message():
    messages = history(4)

    older, recent = split_history(messages, keep_turns=2)

    assert [message.id for message in older] == ["u1", "a1", "u2", "a2"]
    assert [message.id for message in recent] == ["u3", "a3", "u4", "a4", "current"]
    assert split_history(messages, keep_turns=4) == ([], messages)
    assert split_history(history(0), keep_turns=0) == ([], history(0))


@pytest.mark.asyncio
async def test_summary_call_sends_previous_summary_and_logs_static_prompt():
    model = Mock()
    model.ainvoke = AsyncMock(
        return_value=AIMessage(
            content="  The driver reports a noise.  ",
            usage_metadata={"input_tokens": 90, "output_tokens": 12, "total_tokens": 102},
        )
    )
    logged = []

    summary = await summarize_history(
        older_messages=history(1)[:2],
        previous_summary="Earlier: a light came on.",
        user_id=uuid4(),
        model_factory=lambda: model,
        llm_logger=lambda **values: logged.append(values),
    )

    assert summary == "The driver reports a noise."
    system_message, user_message = model.ainvoke.await_args.args[0]
    assert system_message.content == HISTORY_SUMMARY_PROMPT.template
    payload = json.loads(user_message.content)
    assert payload["previous_summary"] == "Earlier: a light came on."
    assert [item["role"] for item in payload["older_messages"]] == ["human", "ai"]
    assert logged[0]["node"] == "history_summary"
    assert logged[0]["prompt_hash"] == HISTORY_SUMMARY_PROMPT.sha256
    assert logged[0]["input_tokens"] == 90
    assert logged[0]["status"] == "success"


@pytest.mark.asyncio
async def test_summary_times_out_twice_and_returns_none():
    model = Mock()

    async def slow(_messages):
        await asyncio.sleep(0.1)

    model.ainvoke = AsyncMock(side_effect=slow)
    logged = []

    summary = await summarize_history(
        older_messages=history(1)[:2],
        previous_summary=None,
        user_id=uuid4(),
        model_factory=lambda: model,
        llm_logger=lambda **values: logged.append(values),
        timeout_seconds=0.001,
    )

    assert summary is None
    assert [call["status"] for call in logged] == ["failed", "failed"]


@pytest.mark.asyncio
async def test_graph_summarises_older_turns_and_injects_summary_into_prompt():
    model = CapturingModel([submit_response()])
    summarizer = AsyncMock(return_value="The driver reports an amber light since Monday.")
    graph = build_graph(model_factory(model), empty_retriever, history_summarizer=summarizer)

    result = await graph.ainvoke(
        {"messages": history(3), "steps": 0, "history_summary": None, "history_summary_through": 0},
        config=base_config(history_keep_turns=1),
    )

    sent = summarizer.await_args.kwargs
    assert [message.id for message in sent["older_messages"]] == ["u1", "a1", "u2", "a2"]
    assert sent["previous_summary"] is None
    agent_messages = model.prompts[0]
    assert [message.id for message in agent_messages[1:]] == ["u3", "a3", "current"]
    assert HISTORY_SUMMARY_HEADER in agent_messages[0].content
    assert agent_messages[0].content.endswith("The driver reports an amber light since Monday.")
    assert result["history_summary"] == "The driver reports an amber light since Monday."
    assert result["history_summary_through"] == 4
    budget = result["context_budget"]
    assert budget["messages_before"] == 7
    assert budget["messages_after"] == 3
    assert budget["summary_generated"] is True
    assert budget["estimated_input_tokens_after"] < budget["estimated_input_tokens_before"]


@pytest.mark.asyncio
async def test_stored_summary_is_reused_and_extended_only_for_uncovered_turns():
    model = CapturingModel([submit_response(), submit_response()])
    summarizer = AsyncMock(return_value="Extended summary.")
    graph = build_graph(model_factory(model), empty_retriever, history_summarizer=summarizer)

    reused = await graph.ainvoke(
        {"messages": history(2), "steps": 0, "history_summary": "Stored.", "history_summary_through": 2},
        config=base_config(history_keep_turns=1),
    )
    summarizer.assert_not_awaited()
    assert reused["history_summary"] == "Stored."
    assert model.prompts[0][0].content.endswith("Stored.")

    extended = await graph.ainvoke(
        {"messages": history(3), "steps": 0, "history_summary": "Stored.", "history_summary_through": 2},
        config=base_config(history_keep_turns=1),
    )
    sent = summarizer.await_args.kwargs
    assert [message.id for message in sent["older_messages"]] == ["u2", "a2"]
    assert sent["previous_summary"] == "Stored."
    assert extended["history_summary_through"] == 4


@pytest.mark.asyncio
async def test_summary_failure_keeps_full_verbatim_history():
    model = CapturingModel([submit_response()])
    summarizer = AsyncMock(return_value=None)
    graph = build_graph(model_factory(model), empty_retriever, history_summarizer=summarizer)

    result = await graph.ainvoke(
        {"messages": history(3), "steps": 0},
        config=base_config(history_keep_turns=1),
    )

    assert [message.id for message in model.prompts[0][1:]] == [
        "u1", "a1", "u2", "a2", "u3", "a3", "current",
    ]
    assert HISTORY_SUMMARY_HEADER not in model.prompts[0][0].content
    assert result.get("history_summary") is None
    assert result["context_budget"]["summary_failed"] is True
    assert result["outcome"] == "result"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("pairs", "reason"),
    [(1, None), (3, "summary_skipped_short")],
    ids=["nothing-older", "older-shorter-than-summary-cap"],
)
async def test_short_history_never_calls_summariser(pairs, reason):
    model = CapturingModel([submit_response()])
    summarizer = AsyncMock()
    graph = build_graph(model_factory(model), empty_retriever, history_summarizer=summarizer)

    result = await graph.ainvoke(
        {"messages": history(pairs, long=False), "steps": 0},
        config=base_config(history_keep_turns=1),
    )

    summarizer.assert_not_awaited()
    assert result["context_budget"]["summary_used"] is False
    assert result["context_budget"].get("summary_skipped_short") is (True if reason else None)
    assert len(model.prompts[0]) == 1 + 2 * pairs + 1
