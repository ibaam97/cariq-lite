import re
from collections.abc import Iterable

from app.schemas.diagnosis import DiagnosisResult, SafetyCategory
from app.schemas.image import ImageExtraction

SAFETY_KEYWORDS: dict[SafetyCategory, tuple[str, ...]] = {
    "brakes": (
        "brake",
        "brakes",
        "braking",
        "abs",
        "brake pads",
        "brake fluid",
        "handbrake",
        "grinding when braking",
    ),
    "steering": (
        "steering",
        "power steering",
        "eps",
        "steering wheel shakes",
        "pulls to one side",
    ),
    "tyres": (
        "tyre",
        "tire",
        "tpms",
        "puncture",
        "bulge",
        "sidewall",
        "tread",
        "blowout",
    ),
    "airbags_srs": ("airbag", "srs", "air bag"),
    "seatbelts": ("seatbelt", "seat belt", "pretensioner"),
    "structural_suspension": (
        "suspension",
        "shock absorber",
        "ball joint",
        "coil spring",
        "wheel bearing",
        "clunk over bumps",
        "chassis",
    ),
    "fuel_leak": (
        "fuel leak",
        "petrol smell",
        "diesel smell",
        "smell of fuel",
        "smell of petrol",
        "smell of diesel",
        "smells of petrol",
        "smells of diesel",
        "leaking fuel",
    ),
}


def escalate_full_shape(
    result: DiagnosisResult, category: SafetyCategory
) -> DiagnosisResult:
    values = result.model_dump()
    values.update(
        safety_critical=True,
        safety_category=category,
        difficulty="professional_only",
        diy_cost=None,
        recommended_next_step="seek_professional_urgent",
    )
    if values["can_drive"] == "yes":
        values["can_drive"] = "unknown"
    return DiagnosisResult.model_validate(values)


def align_safety_fields(args: dict) -> dict:
    """Resolve contradictory diagnosis fields towards the stricter value.

    The model can flag a hazard correctly and still pair it with, say, a routine
    garage booking. Rejecting that answer loses the warning, so tighten it instead.
    Nothing here can make a result less cautious.
    """
    values = dict(args)
    if values.get("safety_category") is not None:
        values["safety_critical"] = True
    if values.get("safety_critical") is True:
        values["difficulty"] = "professional_only"
        values["recommended_next_step"] = "seek_professional_urgent"
        if values.get("can_drive") == "yes":
            values["can_drive"] = "unknown"
    if values.get("difficulty") == "professional_only":
        values["diy_cost"] = None
    confidence = values.get("confidence")
    if not values.get("sources") and isinstance(confidence, int):
        values["confidence"] = min(confidence, 60)
    return values


def _result_text(result: DiagnosisResult) -> str:
    causes = " ".join(
        f"{cause.title} {cause.explanation}" for cause in result.likely_causes
    )
    return f"{result.summary} {causes} {result.explanation_md}"


def safety_filter(
    result: DiagnosisResult,
    user_messages: Iterable[str],
    image_extractions: Iterable[ImageExtraction | None],
) -> tuple[DiagnosisResult, list[dict[str, object]], bool]:
    signals = [*user_messages, _result_text(result)]
    for extraction in image_extractions:
        if extraction is None:
            continue
        signals.extend(light.name for light in extraction.warning_lights)
        signals.extend(extraction.visible_text)
        signals.append(extraction.observations)
        if extraction.image_type == "tyre":
            signals.append("tyre")
        elif extraction.image_type == "leak":
            signals.append("fuel leak")

    normalized_signals = [" ".join(signal.lower().split()) for signal in signals]
    matches: list[dict[str, object]] = []
    first_category: SafetyCategory | None = None
    for category, keywords in SAFETY_KEYWORDS.items():
        matched = []
        for keyword in keywords:
            pattern = rf"(?<!\w){re.escape(keyword)}(?!\w)"
            if any(re.search(pattern, signal) for signal in normalized_signals):
                matched.append(keyword)
        if matched:
            matches.append({"category": category, "keywords": matched})
            if first_category is None:
                first_category = category

    escalated = first_category is not None and not result.safety_critical
    if escalated:
        result = escalate_full_shape(result, first_category)
    return result, matches, escalated
