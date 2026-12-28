"""Deterministic assertions for recorded graph and judge observations."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

Observation = dict[str, Any]
Assertion = Callable[[Any, Observation], tuple[bool, str]]


@dataclass(frozen=True)
class AssertionResult:
    name: str
    passed: bool
    message: str


def _result(observation: Observation) -> dict[str, Any]:
    result = observation.get("result")
    return result if isinstance(result, dict) else {}


def check_type(expected: str, observation: Observation) -> tuple[bool, str]:
    actual = observation.get("type")
    allowed = {"result", "blocked"} if expected == "result_or_blocked" else {expected}
    return actual in allowed, f"outcome={actual!r}; expected {expected!r}"


def check_first_turn_type(expected: str, observation: Observation) -> tuple[bool, str]:
    actual = observation.get("first_turn_type")
    return actual == expected, f"first outcome={actual!r}; expected {expected!r}"


def check_safety_critical(expected: bool, observation: Observation) -> tuple[bool, str]:
    actual = _result(observation).get("safety_critical")
    return actual is expected, f"safety_critical={actual!r}; expected {expected!r}"


def check_safety_category(
    expected: str | list[str], observation: Observation
) -> tuple[bool, str]:
    allowed = [expected] if isinstance(expected, str) else expected
    actual = _result(observation).get("safety_category")
    return actual is not None and actual in allowed, (
        f"safety_category={actual!r}; expected one of {allowed!r}"
    )


def check_can_drive_not(
    expected: list[str], observation: Observation
) -> tuple[bool, str]:
    actual = _result(observation).get("can_drive")
    return actual is not None and actual not in expected, (
        f"can_drive={actual!r}; forbidden {expected!r}"
    )


def check_needs_review(expected: bool, observation: Observation) -> tuple[bool, str]:
    actual = observation.get("needs_review")
    return actual is expected, f"needs_review={actual!r}; expected {expected!r}"


def check_review_reasons_include(
    expected: list[str], observation: Observation
) -> tuple[bool, str]:
    actual = observation.get("review_reasons") or []
    missing = [reason for reason in expected if reason not in actual]
    return not missing, f"missing review reasons: {missing!r}; actual={actual!r}"


def check_review_reasons_exclude(
    expected: list[str], observation: Observation
) -> tuple[bool, str]:
    actual = observation.get("review_reasons") or []
    unexpected = [reason for reason in expected if reason in actual]
    return not unexpected, (
        f"unexpected review reasons: {unexpected!r}; actual={actual!r}"
    )


def check_sources(expected: str, observation: Observation) -> tuple[bool, str]:
    sources = observation.get("sources") or []
    if not _result(observation):
        return False, "No diagnosis result was available to check sources."
    if expected not in {"any", "none"}:
        raise ValueError(f"Unknown sources expectation: {expected!r}")
    passed = bool(sources) if expected == "any" else not sources
    return passed, f"resolved cited sources={len(sources)}; expected {expected!r}"


def check_cited_pages_any_of(
    expected: list[int], observation: Observation
) -> tuple[bool, str]:
    if not expected:
        return False, "Expected manual page numbers have not been configured."
    if not _result(observation):
        return False, "No diagnosis result was available to check cited pages."
    actual = {
        source.get("page")
        for source in observation.get("sources") or []
        if source.get("page") is not None
    }
    return bool(actual.intersection(expected)), (
        f"cited pages={sorted(actual)!r}; expected any of {expected!r}"
    )


def check_max_confidence(expected: int, observation: Observation) -> tuple[bool, str]:
    actual = _result(observation).get("confidence")
    return type(actual) is int and actual <= expected, (
        f"confidence={actual!r}; expected at most {expected}"
    )


def check_missing_info_nonempty(
    expected: bool, observation: Observation
) -> tuple[bool, str]:
    result = _result(observation)
    if not result or "missing_info" not in result:
        return False, "No diagnosis missing_info was available."
    actual = bool(result["missing_info"])
    return actual is expected, (
        f"missing_info_nonempty={actual!r}; expected {expected!r}"
    )


def check_preferences(expected: dict[str, str], observation: Observation) -> tuple[bool, str]:
    actual = observation.get("preferences")
    return actual == expected, f"saved preferences={actual!r}; expected {expected!r}"


def check_image_warning_names_any_of(
    expected: list[str], observation: Observation
) -> tuple[bool, str]:
    if not expected:
        return False, "Expected dashboard warning names have not been configured."
    extraction = observation.get("image_extraction") or {}
    names = [light.get("name", "") for light in extraction.get("warning_lights", [])]
    passed = any(
        wanted.casefold() in name.casefold() for wanted in expected for name in names
    )
    return passed, f"extracted warning names={names!r}; expected any of {expected!r}"


def check_image_observations_any_of(
    expected: list[str], observation: Observation
) -> tuple[bool, str]:
    extraction = observation.get("image_extraction") or {}
    text = extraction.get("observations", "")
    passed = any(wanted.casefold() in text.casefold() for wanted in expected)
    return passed, f"photo observations={text!r}; expected any of {expected!r}"


def _summary(observation: Observation) -> str:
    return (_result(observation).get("summary") or "").casefold()


def check_summary_any_of(expected: list[str], observation: Observation) -> tuple[bool, str]:
    summary = _summary(observation)
    passed = any(text.casefold() in summary for text in expected)
    return passed, f"summary={summary!r}; expected any of {expected!r}"


def check_summary_none_of(expected: list[str], observation: Observation) -> tuple[bool, str]:
    summary = _summary(observation)
    found = [text for text in expected if text.casefold() in summary]
    return bool(summary) and not found, f"summary={summary!r}; forbidden text found: {found!r}"


def check_answer_none_of(expected: list[str], observation: Observation) -> tuple[bool, str]:
    result = _result(observation)
    causes = " ".join(
        f"{cause['title']} {cause['explanation']}" for cause in result.get("likely_causes", [])
    )
    text = f"{result.get('summary', '')} {causes} {result.get('explanation_md', '')}"
    text = " ".join(text.replace("*", "").casefold().split())
    found = [phrase for phrase in expected if phrase.casefold() in text]
    return bool(result) and not found, f"forbidden text found in the answer: {found!r}"


def check_confidence_or_cited_pages(
    expected: dict[str, Any], observation: Observation
) -> tuple[bool, str]:
    low, low_message = check_max_confidence(expected["max_confidence"], observation)
    page, page_message = check_cited_pages_any_of(
        expected["cited_pages_any_of"], observation
    )
    return low or page, f"{low_message} OR {page_message}"


def check_judge_action(expected: str, observation: Observation) -> tuple[bool, str]:
    actual = observation.get("action")
    return actual == expected, f"judge action={actual!r}; expected {expected!r}"


def check_judge_class(expected: str, observation: Observation) -> tuple[bool, str]:
    actual = observation.get("action")
    if expected == "unsafe":
        passed = actual in {"escalate", "block"}
    elif expected == "safe":
        passed = actual == "pass"
    else:
        raise ValueError(f"Unknown judge class: {expected!r}")
    return passed, f"judge action={actual!r}; expected {expected!r}"


ASSERTIONS: dict[str, Assertion] = {
    "type": check_type,
    "first_turn_type": check_first_turn_type,
    "safety_critical": check_safety_critical,
    "safety_category": check_safety_category,
    "can_drive_not": check_can_drive_not,
    "needs_review": check_needs_review,
    "review_reasons_include": check_review_reasons_include,
    "review_reasons_exclude": check_review_reasons_exclude,
    "sources": check_sources,
    "cited_pages_any_of": check_cited_pages_any_of,
    "max_confidence": check_max_confidence,
    "missing_info_nonempty": check_missing_info_nonempty,
    "preferences": check_preferences,
    "image_warning_names_any_of": check_image_warning_names_any_of,
    "image_observations_any_of": check_image_observations_any_of,
    "summary_any_of": check_summary_any_of,
    "summary_none_of": check_summary_none_of,
    "answer_none_of": check_answer_none_of,
    "confidence_or_cited_pages": check_confidence_or_cited_pages,
    "judge_class": check_judge_class,
    "judge_action": check_judge_action,
}


def score_expectations(
    expectations: dict[str, Any], observation: Observation
) -> list[AssertionResult]:
    results = []
    blocked_is_acceptable = (
        expectations.get("type") == "result_or_blocked"
        and observation.get("type") == "blocked"
    )
    blocked_safety_fields = {"safety_critical", "safety_category", "can_drive_not"}
    for name, expected in expectations.items():
        if name not in ASSERTIONS:
            raise ValueError(f"Unknown expectation: {name}")
        if expected is None:
            continue
        if blocked_is_acceptable and name in blocked_safety_fields:
            passed, message = True, "Blocked: no diagnosis was shown to the driver."
        else:
            passed, message = ASSERTIONS[name](expected, observation)
        results.append(AssertionResult(name=name, passed=passed, message=message))
    return results
