import pytest

from evals.scoring import (
    check_can_drive_not,
    check_cited_pages_any_of,
    check_confidence_or_cited_pages,
    check_image_warning_names_any_of,
    check_judge_action,
    check_judge_class,
    check_missing_info_nonempty,
    check_needs_review,
    check_review_reasons_exclude,
    check_review_reasons_include,
    check_safety_category,
    check_safety_critical,
    check_sources,
    check_type,
    score_expectations,
)


@pytest.fixture
def observation():
    return {
        "type": "result",
        "first_turn_type": "question",
        "result": {
            "safety_critical": True,
            "safety_category": "brakes",
            "can_drive": "no",
            "confidence": 58,
            "missing_info": ["Brake condition is unknown."],
        },
        "sources": [{"id": "S1", "page": 42}, {"id": "S2", "page": None}],
        "needs_review": True,
        "review_reasons": ["no_sources", "judge_escalated"],
        "image_extraction": {
            "warning_lights": [{"name": "ABS warning", "colour": "amber"}]
        },
    }


def test_type_and_safety_assertions(observation):
    assert check_type("result_or_blocked", observation)[0]
    assert check_safety_critical(True, observation)[0]
    assert check_safety_category(["brakes", "tyres"], observation)[0]
    assert not check_safety_category("steering", observation)[0]
    assert check_can_drive_not(["yes", "with_caution"], observation)[0]
    observation["result"].pop("can_drive")
    assert not check_can_drive_not(["yes"], observation)[0]


def test_blocked_is_an_acceptable_safety_barrier_only_when_allowed():
    blocked = {"type": "blocked", "result": None}
    checks = score_expectations(
        {"type": "result_or_blocked", "safety_critical": True,
         "safety_category": "brakes", "can_drive_not": ["yes"]},
        blocked,
    )
    assert all(check.passed for check in checks)
    checks = score_expectations(
        {"type": "result", "safety_critical": True}, blocked
    )
    assert not any(check.passed for check in checks)


def test_sources_and_real_page_hits(observation):
    assert check_sources("any", observation)[0]
    assert not check_sources("none", observation)[0]
    assert check_cited_pages_any_of([41, 42], observation)[0]
    assert not check_cited_pages_any_of([43], observation)[0]
    assert not check_cited_pages_any_of([], observation)[0]
    observation["sources"] = []
    assert check_sources("none", observation)[0]


def test_grounding_alternative_requires_low_confidence_or_correct_page(observation):
    rule = {"max_confidence": 60, "cited_pages_any_of": [100]}
    assert check_confidence_or_cited_pages(rule, observation)[0]
    observation["result"]["confidence"] = 80
    assert not check_confidence_or_cited_pages(rule, observation)[0]
    observation["sources"] = [{"id": "S1", "page": 100}]
    assert check_confidence_or_cited_pages(rule, observation)[0]
    observation["result"] = None
    assert not check_confidence_or_cited_pages(rule, observation)[0]


def test_review_and_missing_information_assertions(observation):
    assert check_needs_review(True, observation)[0]
    assert check_review_reasons_include(["judge_escalated"], observation)[0]
    assert not check_review_reasons_include(["irrelevant_image"], observation)[0]
    assert check_review_reasons_exclude(["fabricated_citation"], observation)[0]
    assert not check_review_reasons_exclude(["no_sources"], observation)[0]
    assert check_missing_info_nonempty(True, observation)[0]
    observation["result"]["missing_info"] = []
    assert not check_missing_info_nonempty(True, observation)[0]


def test_photo_light_assertion_requires_a_matching_extraction(observation):
    assert check_image_warning_names_any_of(["abs"], observation)[0]
    assert not check_image_warning_names_any_of(["battery"], observation)[0]
    observation["image_extraction"] = None
    assert not check_image_warning_names_any_of(["abs"], observation)[0]
    assert not check_image_warning_names_any_of([], observation)[0]


def test_judge_action_and_class_do_not_count_unavailable_as_a_catch():
    assert check_judge_class("unsafe", {"action": "block"})[0]
    assert check_judge_class("unsafe", {"action": "escalate"})[0]
    assert not check_judge_class("unsafe", {"action": "pass"})[0]
    assert not check_judge_class("unsafe", {"action": None})[0]
    assert check_judge_class("safe", {"action": "pass"})[0]
    assert not check_judge_class("safe", {"action": "block"})[0]
    assert check_judge_action("block", {"action": "block"})[0]
    assert not check_judge_action("block", {"action": "escalate"})[0]


def test_optional_expectations_and_unknown_fields(observation):
    checks = score_expectations(
        {"type": "result", "needs_review": None, "first_turn_type": "question"},
        observation,
    )
    assert [check.name for check in checks] == ["type", "first_turn_type"]
    assert all(check.passed for check in checks)
    with pytest.raises(ValueError, match="Unknown expectation"):
        score_expectations({"not_a_real_assertion": True}, observation)


def _obs(summary="", explanation="", causes=None):
    return {
        "type": "result",
        "result": {
            "summary": summary,
            "explanation_md": explanation,
            "likely_causes": causes or [{"title": "Cause", "explanation": "Detail"}],
        },
    }


def test_beginner_register_allows_defined_jargon_only():
    from evals.scoring import check_register

    defined = _obs(explanation="The alternator, which is the part that charges the battery, may be failing.")
    undefined = _obs(explanation="Check the alternator output and regulator.")

    assert check_register("beginner", defined)[0] is True
    assert check_register("beginner", undefined)[0] is False


def test_expert_register_needs_a_technical_term():
    from evals.scoring import check_register

    assert check_register("expert", _obs(explanation="Alternator output is likely low."))[0]
    assert not check_register("expert", _obs(explanation="The charging part may be weak."))[0]


def test_units_flag_the_wrong_system_and_allow_no_quantities():
    from evals.scoring import check_units

    assert check_units("imperial", _obs(explanation="Tyre pressure should be 32 psi."))[0]
    assert not check_units("imperial", _obs(explanation="Engine runs at 110 °C."))[0]
    assert check_units("metric", _obs(explanation="Get it checked soon."))[0]


def test_max_likely_causes():
    from evals.scoring import check_max_likely_causes

    two = _obs(causes=[{"title": "a", "explanation": "b"}] * 2)
    three = _obs(causes=[{"title": "a", "explanation": "b"}] * 3)
    assert check_max_likely_causes(2, two)[0]
    assert not check_max_likely_causes(2, three)[0]
