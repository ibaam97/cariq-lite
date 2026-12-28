import pytest
from pydantic import ValidationError

from app.schemas.diagnosis import MAX_EXPLANATION_LENGTH, CostRange, DiagnosisResult


def valid_diagnosis(**changes):
    values = {
        "summary": "Check the charging system.",
        "likely_causes": [
            {
                "title": "Low battery voltage",
                "likelihood": "medium",
                "explanation": "The reported symptom can occur when voltage is low.",
            }
        ],
        "confidence": 80,
        "safety_critical": False,
        "safety_category": None,
        "can_drive": "yes",
        "difficulty": "diy_easy",
        "diy_cost": None,
        "recommended_next_step": "monitor",
        "sources": ["S1"],
        "missing_info": [],
        "explanation_md": "The manual describes this warning.",
    }
    values.update(changes)
    return values


def test_safety_critical_result_passes_all_safety_invariants():
    result = DiagnosisResult.model_validate(
        valid_diagnosis(
            safety_critical=True,
            safety_category="brakes",
            can_drive="no",
            difficulty="professional_only",
            recommended_next_step="seek_professional_urgent",
        )
    )

    assert result.safety_critical


@pytest.mark.parametrize(
    "changes",
    [
        {"safety_category": None},
        {"difficulty": "diy_easy"},
        {"diy_cost": {"min_minor": 1, "max_minor": 2, "currency": "EUR"}},
        {"recommended_next_step": "monitor"},
        {"can_drive": "yes"},
    ],
)
def test_safety_critical_result_rejects_each_invariant_violation(changes):
    values = valid_diagnosis(
        safety_critical=True,
        safety_category="brakes",
        can_drive="no",
        difficulty="professional_only",
        recommended_next_step="seek_professional_urgent",
    )
    values.update(changes)
    with pytest.raises(ValidationError):
        DiagnosisResult.model_validate(values)


def test_safety_category_requires_safety_critical_flag():
    with pytest.raises(ValidationError, match="requires safety_critical"):
        DiagnosisResult.model_validate(
            valid_diagnosis(safety_category="steering")
        )


def test_non_safety_critical_result_with_no_category_is_valid():
    result = DiagnosisResult.model_validate(valid_diagnosis())
    assert result.safety_category is None


def test_professional_only_without_cost_is_valid():
    result = DiagnosisResult.model_validate(
        valid_diagnosis(difficulty="professional_only", diy_cost=None)
    )
    assert result.diy_cost is None


def test_professional_only_with_cost_is_invalid():
    with pytest.raises(ValidationError, match="cannot include a DIY cost"):
        DiagnosisResult.model_validate(
            valid_diagnosis(
                difficulty="professional_only",
                diy_cost={"min_minor": 100, "max_minor": 200, "currency": "GBP"},
            )
        )


def test_cost_range_ordered_values_are_valid():
    assert CostRange(min_minor=100, max_minor=200, currency="EUR").max_minor == 200


def test_cost_range_rejects_minimum_above_maximum():
    with pytest.raises(ValidationError, match="min_minor must be less than"):
        CostRange(min_minor=201, max_minor=200, currency="GBP")


def test_ungrounded_result_with_missing_information_and_limited_confidence_is_valid():
    result = DiagnosisResult.model_validate(
        valid_diagnosis(
            sources=[],
            missing_info=["No matching manual passage was found."],
            confidence=60,
        )
    )
    assert result.confidence == 60


def test_ungrounded_result_requires_missing_information():
    with pytest.raises(ValidationError, match="must explain what information is missing"):
        DiagnosisResult.model_validate(
            valid_diagnosis(sources=[], missing_info=[])
        )


def test_ungrounded_result_confidence_is_capped():
    with pytest.raises(ValidationError, match="cannot have confidence above 60"):
        DiagnosisResult.model_validate(
            valid_diagnosis(
                sources=[],
                missing_info=["No manual passages available."],
                confidence=61,
            )
        )


def test_slightly_long_explanation_is_kept():
    result = DiagnosisResult.model_validate(valid_diagnosis(explanation_md="a" * 2300))
    assert len(result.explanation_md) == 2300


def test_tool_schema_advertises_a_lower_limit_than_the_one_enforced():
    schema = DiagnosisResult.model_json_schema()
    assert schema["properties"]["explanation_md"]["maxLength"] == 2000
    with pytest.raises(ValidationError):
        DiagnosisResult.model_validate(
            valid_diagnosis(explanation_md="a" * (MAX_EXPLANATION_LENGTH + 1))
        )
