from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

SafetyCategory = Literal[
    "brakes",
    "steering",
    "tyres",
    "airbags_srs",
    "seatbelts",
    "structural_suspension",
    "fuel_leak",
]


# Models cannot count characters, so the tool schema advertises a lower limit than
# the one enforced. A slightly long answer is kept instead of failing the turn.
MAX_EXPLANATION_LENGTH = 4000


def _text(*, target: int, limit: int):
    return Field(max_length=limit, json_schema_extra={"maxLength": target})


class CostRange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_minor: int = Field(ge=0)
    max_minor: int = Field(ge=0)
    currency: Literal["EUR", "GBP"]

    @model_validator(mode="after")
    def validate_range(self):
        if self.min_minor > self.max_minor:
            raise ValueError("min_minor must be less than or equal to max_minor")
        return self


class LikelyCause(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = _text(target=120, limit=200)
    likelihood: Literal["high", "medium", "low"]
    explanation: str = _text(target=600, limit=1200)


class DiagnosisResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = _text(target=300, limit=600)
    likely_causes: list[LikelyCause] = Field(min_length=1, max_length=3)
    confidence: int = Field(ge=0, le=100)
    safety_critical: bool
    safety_category: SafetyCategory | None = None
    can_drive: Literal["yes", "with_caution", "no", "unknown"]
    difficulty: Literal["diy_easy", "diy_moderate", "professional_only"]
    diy_cost: CostRange | None = None
    recommended_next_step: Literal[
        "monitor", "diy_fix", "book_garage", "seek_professional_urgent"
    ]
    sources: list[str] = Field(default_factory=list)
    missing_info: list[str] = Field(default_factory=list)
    explanation_md: str = _text(target=2000, limit=MAX_EXPLANATION_LENGTH)

    @model_validator(mode="after")
    def validate_safety_and_grounding(self):
        if self.safety_critical and self.safety_category is None:
            raise ValueError("Safety-critical results require a safety_category")
        if self.safety_critical and self.difficulty != "professional_only":
            raise ValueError("Safety-critical results must be professional_only")
        if self.safety_critical and self.diy_cost is not None:
            raise ValueError("Safety-critical results cannot include a DIY cost")
        if (
            self.safety_critical
            and self.recommended_next_step != "seek_professional_urgent"
        ):
            raise ValueError(
                "Safety-critical results must recommend urgent professional help"
            )
        if self.safety_critical and self.can_drive == "yes":
            raise ValueError("Safety-critical results cannot say the car is safe to drive")
        if self.safety_category is not None and not self.safety_critical:
            raise ValueError("A safety_category requires safety_critical=true")
        if self.difficulty == "professional_only" and self.diy_cost is not None:
            raise ValueError("Professional-only repairs cannot include a DIY cost")
        if not self.sources:
            if not self.missing_info:
                raise ValueError("Ungrounded results must explain what information is missing")
            if self.confidence > 60:
                raise ValueError("Ungrounded results cannot have confidence above 60")
        return self


class SearchManual(BaseModel):
    """Search this car's owner manual. Use specific terms (warning light name, system, symptom)."""

    model_config = ConfigDict(extra="ignore")

    query: str = Field(min_length=3, max_length=200)


class AskUser(BaseModel):
    """Ask the driver ONE clarifying question. Ends your turn."""

    model_config = ConfigDict(extra="ignore")

    question: str = Field(max_length=300)
