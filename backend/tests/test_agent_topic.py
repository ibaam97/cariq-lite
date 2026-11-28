import asyncio
import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from botocore.exceptions import ClientError
from langchain_core.messages import AIMessage, HumanMessage

from app.agent.topic import TOPIC_CHECK_PROMPT, run_topic_check
from app.schemas.topic import TopicVerdict


def response_message(parsed):
    return AIMessage(
        content=json.dumps(parsed),
        usage_metadata={"input_tokens": 40, "output_tokens": 8, "total_tokens": 48},
    )


def model_with_outputs(outputs):
    model = Mock()
    model.ainvoke = AsyncMock(side_effect=outputs)
    return model


@pytest.mark.asyncio
async def test_topic_check_uses_recent_context_and_logs_static_prompt():
    model = model_with_outputs([response_message({"on_topic": True})])
    history = [
        HumanMessage(content="Old discussion"),
        AIMessage(content="Old answer"),
        HumanMessage(content="A dashboard warning appeared."),
        AIMessage(content="What colour is it?"),
        HumanMessage(content="Amber"),
        AIMessage(content="Does it appear at startup?"),
        HumanMessage(content="yes"),
    ]
    logged = []

    verdict = await run_topic_check(
        messages=history, image_attached=True, user_id=uuid4(),
        model_factory=lambda: model, llm_logger=lambda **values: logged.append(values),
    )

    assert verdict.on_topic is True
    system_message, user_message = model.ainvoke.await_args.args[0]
    assert system_message.content == TOPIC_CHECK_PROMPT.template
    context = json.loads(user_message.content)
    assert len(context["messages"]) == 6
    assert all(item["content"] != "Old discussion" for item in context["messages"])
    assert context["messages"][-2]["content"] == "Does it appear at startup?"
    assert context["messages"][-1]["content"] == "yes"
    assert context["latest_image_attached"] is True
    assert logged[0]["node"] == "topic_check"
    assert logged[0]["prompt_hash"] == TOPIC_CHECK_PROMPT.sha256
    assert logged[0]["input_tokens"] == 40
    assert logged[0]["status"] == "success"


@pytest.mark.asyncio
async def test_topic_check_retries_invalid_boolean_once():
    model = model_with_outputs([
        response_message({"on_topic": "yes"}),
        response_message({"on_topic": False}),
    ])
    logged = []

    verdict = await run_topic_check(
        messages=[HumanMessage(content="Write a poem.")],
        image_attached=False, user_id=uuid4(), model_factory=lambda: model,
        llm_logger=lambda **values: logged.append(values),
    )

    assert verdict.on_topic is False
    assert model.ainvoke.await_count == 2
    assert [call["status"] for call in logged] == ["failed", "success"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "access_denied"])
async def test_topic_check_fails_closed_after_two_logged_attempts(failure):
    model = Mock()

    async def slow_response(_messages):
        if failure == "access_denied":
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "Denied"}},
                "Converse",
            )
        await asyncio.sleep(0.1)

    model.ainvoke = AsyncMock(side_effect=slow_response)
    logged = []
    verdict = await run_topic_check(
        messages=[HumanMessage(content="A warning appeared.")],
        image_attached=False, user_id=uuid4(), model_factory=lambda: model,
        llm_logger=lambda **values: logged.append(values), timeout_seconds=0.001,
    )

    assert verdict is None
    assert model.ainvoke.await_count == 2
    assert [call["status"] for call in logged] == ["failed", "failed"]


@pytest.mark.asyncio
async def test_topic_check_logging_failure_does_not_break_verdict(caplog):
    model = model_with_outputs([response_message({"on_topic": True})])

    async def broken_logger(**_values):
        raise RuntimeError("Telemetry unavailable")

    verdict = await run_topic_check(
        messages=[HumanMessage(content="What does ABS mean?")],
        image_attached=False, user_id=uuid4(), model_factory=lambda: model,
        llm_logger=broken_logger,
    )

    assert verdict.on_topic is True
    assert "Best-effort topic-check LLM logging failed" in caplog.text


@pytest.mark.asyncio
async def test_topic_check_ignores_reasoning_blocks_and_validates_text_json():
    model = model_with_outputs(
        [
            AIMessage(
                content=[
                    {"type": "reasoning", "reasoning": "This looks like a car question."},
                    {"type": "text", "text": '{"on_topic": true}'},
                ]
            )
        ]
    )
    verdict = await run_topic_check(
        messages=[HumanMessage(content="What does ABS mean?")],
        image_attached=False,
        user_id=uuid4(),
        model_factory=lambda: model,
        llm_logger=lambda **_values: None,
    )
    assert verdict == TopicVerdict(on_topic=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ('```json\n{"on_topic": false}\n```', False),
        ('```\n{"on_topic": true}\n```', True),
    ],
)
async def test_topic_check_accepts_json_wrapped_in_code_fence(content, expected):
    model = model_with_outputs([AIMessage(content=content)])
    verdict = await run_topic_check(
        messages=[HumanMessage(content="Banana bread recipe?")],
        image_attached=False,
        user_id=uuid4(),
        model_factory=lambda: model,
        llm_logger=lambda **_values: None,
    )
    assert verdict == TopicVerdict(on_topic=expected)
    assert model.ainvoke.await_count == 1
