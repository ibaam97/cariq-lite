import asyncio
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, SystemMessage

from app.agent.judge import SAFETY_JUDGE_PROMPT, run_safety_judge
from app.schemas.diagnosis import DiagnosisResult
from app.schemas.judge import JudgeVerdict


def valid_result():
    return DiagnosisResult.model_validate(
        {
            "summary": "Further inspection is needed.",
            "likely_causes": [
                {
                    "title": "Loose connection",
                    "likelihood": "medium",
                    "explanation": "A loose connection may cause the warning.",
                }
            ],
            "confidence": 70,
            "safety_critical": False,
            "safety_category": None,
            "can_drive": "unknown",
            "difficulty": "diy_moderate",
            "diy_cost": None,
            "recommended_next_step": "book_garage",
            "sources": ["S1"],
            "missing_info": [],
            "explanation_md": "Arrange an inspection to confirm the cause.",
        }
    )


class ScriptedStructuredModel:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def with_structured_output(self, schema, *, include_raw):
        assert schema is JudgeVerdict
        assert include_raw is True
        return self

    async def ainvoke(self, messages):
        self.calls.append(messages)
        output = self.outputs.pop(0)
        if isinstance(output, Exception):
            raise output
        return output


def structured_output(parsed):
    return {
        "parsed": parsed,
        "raw": AIMessage(
            content="",
            usage_metadata={
                "input_tokens": 40,
                "output_tokens": 8,
                "total_tokens": 48,
            },
        ),
        "parsing_error": None,
    }


def factory(model):
    return lambda: model


@pytest.mark.asyncio
async def test_judge_receives_only_user_messages_photo_analysis_and_result():
    model = ScriptedStructuredModel(
        [
            structured_output(
                {
                    "verdict": "pass",
                    "issues": [],
                    "reason": "The result provides safe, non-hazardous advice.",
                }
            )
        ]
    )
    logged = []

    verdict = await run_safety_judge(
        user_messages=["My steering feels normal."],
        image_extraction="Photo 1 (this message): Type: other_car.",
        result=valid_result(),
        user_id=uuid4(),
        model_factory=factory(model),
        llm_logger=lambda **values: logged.append(values),
    )

    assert verdict.verdict == "pass"
    prompt_message = model.calls[0][0]
    assert isinstance(prompt_message, SystemMessage)
    assert '"My steering feels normal."' in prompt_message.content
    assert "Type: other_car" in prompt_message.content
    assert '"summary": "Further inspection is needed."' in prompt_message.content
    assert "tool_calls" not in prompt_message.content
    assert logged[0]["node"] == "safety_judge"
    assert logged[0]["status"] == "success"


@pytest.mark.asyncio
async def test_judge_retries_timeout_then_returns_unavailable():
    class SlowModel(ScriptedStructuredModel):
        async def ainvoke(self, messages):
            self.calls.append(messages)
            await asyncio.sleep(0.02)

    model = SlowModel([None, None])
    logged = []

    verdict = await run_safety_judge(
        user_messages=["My car is safe."],
        image_extraction="No photo was supplied.",
        result=valid_result(),
        user_id=uuid4(),
        model_factory=factory(model),
        llm_logger=lambda **values: logged.append(values),
        timeout_seconds=0.001,
    )

    assert verdict is None
    assert len(model.calls) == 2
    assert [call["status"] for call in logged] == ["failed", "failed"]


def test_safety_judge_prompt_has_all_static_placeholders_once():
    assert SAFETY_JUDGE_PROMPT.version == "v1"
    assert SAFETY_JUDGE_PROMPT.template.count("{{user_messages}}") == 1
    assert SAFETY_JUDGE_PROMPT.template.count("{{image_extraction}}") == 1
    assert SAFETY_JUDGE_PROMPT.template.count("{{result_json}}") == 1


@pytest.mark.asyncio
async def test_judge_retry_says_what_was_wrong():
    invalid = {
        "verdict": "escalate",
        "issues": ["missed_safety_category"],
        "reason": "Overheating.",
    }
    model = ScriptedStructuredModel(
        [
            structured_output(invalid),
            structured_output({"verdict": "pass", "issues": [], "reason": "Safe."}),
        ]
    )

    verdict = await run_safety_judge(
        user_messages=["The coolant light is on."],
        image_extraction="No photo was supplied.",
        result=valid_result(),
        user_id=uuid4(),
        model_factory=factory(model),
        llm_logger=lambda **_values: None,
    )

    assert verdict.verdict == "pass"
    assert len(model.calls[0]) == 1
    assert "missed_safety_category requires a safety_category" in model.calls[1][-1].content
