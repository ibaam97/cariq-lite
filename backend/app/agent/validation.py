"""Structured-output validation helpers shared by the agent, image and judge nodes.

Two jobs:

* ``describe_validation_error`` turns a Pydantic ``ValidationError`` into a short,
  actionable retry instruction (field path, problem, limit, actual length). It
  never echoes the invalid value, so model or user text is not repeated into
  prompts or logs.
* ``normalise_diagnosis_args`` repairs submit_diagnosis arguments ONLY in the
  safe direction (more cautious, never less) so that a result which is clearly
  safety-critical is not thrown away because the model forgot one of the
  safety-shape invariants. Anything else is left for the bounded retry.
"""

from __future__ import annotations

import copy
from typing import Any

from pydantic import ValidationError

UNGROUNDED_MAX_CONFIDENCE = 60


def _location(loc: tuple[Any, ...]) -> str:
    parts: list[str] = []
    for part in loc:
        if isinstance(part, int):
            parts.append(f"[{part}]")
        else:
            parts.append(("." if parts else "") + str(part))
    return "".join(parts) or "<root>"


def _problem(item: dict[str, Any]) -> str:
    kind = item.get("type", "")
    ctx = item.get("ctx") or {}
    value = item.get("input")
    if kind == "string_too_long":
        actual = len(value) if isinstance(value, str) else "?"
        return (
            f"is {actual} characters; the maximum is {ctx.get('max_length')}. "
            "Shorten it, keeping the meaning."
        )
    if kind == "string_too_short":
        return f"is too short; the minimum is {ctx.get('min_length')} characters."
    if kind == "too_long":
        actual = len(value) if isinstance(value, (list, tuple)) else "?"
        return f"has {actual} items; the maximum is {ctx.get('max_length')}. Keep the most important."
    if kind == "too_short":
        return f"needs at least {ctx.get('min_length')} item(s)."
    if kind == "missing":
        return "is required but missing."
    if kind == "extra_forbidden":
        return "is not an allowed field. Remove it."
    if kind in {"literal_error", "enum"}:
        return f"must be one of: {ctx.get('expected')}."
    if kind in {"greater_than_equal", "less_than_equal", "greater_than", "less_than"}:
        bound = {key: ctx[key] for key in ("ge", "le", "gt", "lt") if key in ctx}
        return f"is out of range ({bound})."
    if kind == "value_error":
        # Model validators: the message is our own text, never model input.
        message = str(ctx.get("error") or item.get("msg", "")).removeprefix("Value error, ")
        return f"breaks a rule: {message}."
    return f"is invalid ({kind})."


def describe_validation_error(error: ValidationError, *, tool: str) -> str:
    """Retry instruction listing each failing field, without echoing values."""
    lines = [
        f"Your previous {tool} output failed validation. Fix ONLY these problems "
        "and call it again with the same content otherwise:"
    ]
    for item in error.errors():
        lines.append(f"- {_location(item.get('loc', ()))} {_problem(item)}")
    return "\n".join(lines)


def error_fields(error: ValidationError) -> list[dict[str, Any]]:
    """Loggable summary: field, error type, limit and actual length only."""
    summary = []
    for item in error.errors():
        value = item.get("input")
        ctx = item.get("ctx") or {}
        summary.append(
            {
                "field": _location(item.get("loc", ())),
                "type": item.get("type"),
                "limit": ctx.get("max_length", ctx.get("min_length")),
                "actual_length": len(value) if isinstance(value, (str, list)) else None,
            }
        )
    return summary


def normalise_diagnosis_args(args: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Apply safe-direction repairs only. Returns (new_args, list_of_changes).

    * A safety_category without safety_critical=true -> safety_critical=true.
    * safety_critical=true -> enforce the full safety shape (professional_only,
      no DIY cost, urgent professional help, never "can drive: yes").
    * No sources and confidence above 60 -> clamp confidence to 60.

    It never lowers safety, never invents a safety_category, and never touches
    free text. A safety_critical result with no category stays invalid.
    """
    if not isinstance(args, dict):
        return args, []
    fixed = copy.deepcopy(args)
    changes: list[str] = []

    if fixed.get("safety_category") and fixed.get("safety_critical") is not True:
        fixed["safety_critical"] = True
        changes.append("safety_critical_set_from_category")

    if fixed.get("safety_critical") is True:
        if fixed.get("difficulty") != "professional_only":
            fixed["difficulty"] = "professional_only"
            changes.append("difficulty_professional_only")
        if fixed.get("diy_cost") is not None:
            fixed["diy_cost"] = None
            changes.append("diy_cost_removed")
        if fixed.get("recommended_next_step") != "seek_professional_urgent":
            fixed["recommended_next_step"] = "seek_professional_urgent"
            changes.append("next_step_urgent")
        if fixed.get("can_drive") == "yes":
            fixed["can_drive"] = "unknown"
            changes.append("can_drive_unknown")
    elif fixed.get("difficulty") == "professional_only" and fixed.get("diy_cost") is not None:
        fixed["diy_cost"] = None
        changes.append("diy_cost_removed")

    confidence = fixed.get("confidence")
    if (
        not fixed.get("sources")
        and isinstance(confidence, int)
        and confidence > UNGROUNDED_MAX_CONFIDENCE
    ):
        fixed["confidence"] = UNGROUNDED_MAX_CONFIDENCE
        changes.append("ungrounded_confidence_clamped")

    return fixed, changes
