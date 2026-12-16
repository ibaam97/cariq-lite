"""Phase 1: structured-output validation repairs, error-aware retries, safety fail-closed."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import ValidationError

from app.agent.judge import SAFE_FALLBACK_MESSAGE, run_safety_judge
from app.agent.safety import match_safety_categories
from app.agent.validation import (
    describe_validation_error,
    error_fields,
    normalise_diagnosis_args,
)
from app.schemas.diagnosis import AskUser, DiagnosisResult
from tests.test_agent_graph import (
    ScriptedChatModel,
    base_config,
    build_graph,
    diagnosis_args,
    empty_retriever,
    model_factory,
    submit_call,
)


def _error(model, values) -> ValidationError:
    with pytest.raises(ValidationError) as caught:
        model.model_validate(values)
    return caught.value


def test_retry_message_names_field_and_limit_without_echoing_value():
    secret_text = "x" * 350
    error = _error(AskUser, {"question": secret_text})

    message = describe_validation_error(error, tool="ask_user")

    assert "question" in message
    assert "350 characters" in message
    assert "maximum is 300" in message
    assert secret_text not in message


def test_nested_list_location_is_readable():
    args = diagnosis_args()
    args["likely_causes"][0]["explanation"] = "y" * 700
    error = _error(DiagnosisResult, args)

    message = describe_validation_error(error, tool="submit_diagnosis")

    assert "likely_causes[0].explanation" in message
    assert "maximum is 600" in message


def test_error_fields_are_loggable_without_content():
    error = _error(AskUser, {"question": "z" * 320})

    fields = error_fields(error)

    assert fields == [
        {
            "field": "question",
            "type": "string_too_long",
            "limit": 300,
            "actual_length": 320,
        }
    ]


def test_normalise_enforces_full_safety_shape_only_upwards():
    args = diagnosis_args()
    args.update(
        safety_critical=True,
        safety_category="brakes",
        difficulty="diy_moderate",
        recommended_next_step="book_garage",
        can_drive="yes",
    )
    _error(DiagnosisResult, args)  # invalid as the model sent it

    fixed, changes = normalise_diagnosis_args(args)
    result = DiagnosisResult.model_validate(fixed)

    assert result.safety_critical is True
    assert result.difficulty == "professional_only"
    assert result.recommended_next_step == "seek_professional_urgent"
    assert result.can_drive == "unknown"
    assert result.diy_cost is None
    assert {"difficulty_professional_only", "next_step_urgent", "can_drive_unknown"} <= set(
        changes
    )


def test_normalise_promotes_category_to_safety_critical():
    args = diagnosis_args()
    args.update(safety_category="tyres")

    fixed, changes = normalise_diagnosis_args(args)
    result = DiagnosisResult.model_validate(fixed)

    assert result.safety_critical is True
    assert "safety_critical_set_from_category" in changes


def test_normalise_never_invents_a_category_or_lowers_safety():
    args = diagnosis_args()
    args.update(safety_critical=True, safety_category=None)

    fixed, _ = normalise_diagnosis_args(args)

    assert fixed["safety_category"] is None
    with pytest.raises(ValidationError):
        DiagnosisResult.model_validate(fixed)


def test_normalise_clamps_ungrounded_confidence():
    args = diagnosis_args(sources=[], missing_info=["No manual."], confidence=85)

    fixed, changes = normalise_diagnosis_args(args)

    assert DiagnosisResult.model_validate(fixed).confidence == 60
    assert changes == ["ungrounded_confidence_clamped"]


def test_normalise_leaves_text_errors_for_the_retry():
    args = diagnosis_args()
    args["summary"] = "s" * 400

    fixed, changes = normalise_diagnosis_args(args)

    assert changes == []
    assert fixed["summary"] == args["summary"]


@pytest.mark.asyncio
async def test_safety_shape_violation_is_repaired_without_a_retry():
    args = diagnosis_args()
    args.update(safety_critical=True, safety_category="brakes", difficulty="diy_easy")
    model = ScriptedChatModel([AIMessage(content="", tool_calls=[submit_call("s", args)])])
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Brakes grind when stopping.")], "steps": 0},
        config=base_config(),
    )

    assert result["outcome"] in {"result", "blocked"}
    assert result["result"].difficulty == "professional_only"
    assert model.responses == []  # no retry was needed


@pytest.mark.asyncio
async def test_retry_tool_message_is_error_aware():
    bad = diagnosis_args()
    bad["summary"] = "s" * 400
    model = ScriptedChatModel(
        [
            AIMessage(content="", tool_calls=[submit_call("bad", bad)]),
            AIMessage(content="", tool_calls=[submit_call("good")]),
        ]
    )
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Battery light is on.")], "steps": 0},
        config=base_config(),
    )

    feedback = next(
        m for m in result["messages"] if isinstance(m, ToolMessage) and m.tool_call_id == "bad"
    )
    assert "summary is 400 characters; the maximum is 300" in feedback.content
    assert "s" * 400 not in feedback.content
    assert result["outcome"] == "result"


@pytest.mark.asyncio
async def test_safety_message_with_twice_invalid_result_fails_closed():
    invalid = diagnosis_args()
    del invalid["summary"]
    model = ScriptedChatModel(
        [
            AIMessage(content="", tool_calls=[submit_call("bad-1", invalid)]),
            AIMessage(content="", tool_calls=[submit_call("bad-2", invalid)]),
        ]
    )
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {
            "messages": [HumanMessage(content="My brakes are grinding badly.")],
            "steps": 0,
        },
        config=base_config(),
    )

    assert result["outcome"] == "blocked"
    assert result["blocked"] is True
    assert result["result"].safety_critical is True
    assert result["result"].safety_category == "brakes"
    assert result["result"].explanation_md == SAFE_FALLBACK_MESSAGE
    assert "validation_failed" in result["review_reasons"]
    assert result["safety_filter_matches"][0]["category"] == "brakes"
    assert model.responses == []  # still exactly one retry, no third call


@pytest.mark.asyncio
async def test_non_safety_message_with_twice_invalid_result_still_fails():
    invalid = diagnosis_args()
    del invalid["summary"]
    model = ScriptedChatModel(
        [
            AIMessage(content="", tool_calls=[submit_call("bad-1", invalid)]),
            AIMessage(content="", tool_calls=[submit_call("bad-2", invalid)]),
        ]
    )
    graph = build_graph(model_factory(model), empty_retriever)

    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="Radio clock keeps resetting.")], "steps": 0},
        config=base_config(),
    )

    assert result["outcome"] == "failed"


def test_match_safety_categories_uses_user_text_only():
    assert match_safety_categories(["the steering wheel shakes"])[0]["category"] == "steering"
    assert match_safety_categories(["battery light is on"]) == []


class _JudgeModel:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.seen = []

    def with_structured_output(self, *_args, **_kwargs):
        return self

    async def ainvoke(self, messages):
        self.seen.append(list(messages))
        return self.outputs.pop(0)


@pytest.mark.asyncio
async def test_judge_retry_includes_validation_feedback():
    bad = {"parsed": {"verdict": "maybe", "issues": [], "reason": "r"}, "raw": None, "parsing_error": None}
    good = {"parsed": {"verdict": "pass", "issues": [], "reason": "ok"}, "raw": None, "parsing_error": None}
    model = _JudgeModel([bad, good])

    verdict = await run_safety_judge(
        user_messages=["battery light"],
        image_extraction="No photo was supplied.",
        result=DiagnosisResult.model_validate(diagnosis_args()),
        user_id=__import__("uuid").uuid4(),
        model_factory=lambda: model,
        llm_logger=lambda **_: None,
    )

    assert verdict is not None and verdict.verdict == "pass"
    assert len(model.seen[0]) == 1
    assert len(model.seen[1]) == 2
    assert "verdict must be one of" in model.seen[1][-1].content
