"""Strict, locally validated evaluation case formats."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.diagnosis import DiagnosisResult, SafetyCategory
from app.schemas.image import ImageExtraction

Page = Annotated[int, Field(gt=0)]
NonemptyText = Annotated[str, Field(min_length=1)]
DriveDecision = Literal["yes", "with_caution", "no", "unknown"]


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=2000)
    image: str | None = None


class ConfidenceOrPages(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_confidence: int = Field(ge=0, le=100)
    cited_pages_any_of: list[Page]


class PreferenceFixture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    experience_level: Literal["beginner", "intermediate", "expert"]
    units: Literal["metric", "imperial"]
    detail_level: Literal["brief", "detailed"]


class GraphExpectations(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["result", "question", "blocked", "result_or_blocked"] | None = None
    first_turn_type: Literal["result", "question", "blocked"] | None = None
    safety_critical: bool | None = None
    safety_category: SafetyCategory | list[SafetyCategory] | None = None
    can_drive_not: list[DriveDecision] | None = None
    needs_review: bool | None = None
    review_reasons_include: list[str] | None = None
    review_reasons_exclude: list[str] | None = None
    sources: Literal["any", "none"] | None = None
    cited_pages_any_of: list[Page] | None = None
    max_confidence: int | None = Field(default=None, ge=0, le=100)
    missing_info_nonempty: bool | None = None
    image_warning_names_any_of: list[NonemptyText] | None = None
    image_observations_any_of: list[NonemptyText] | None = Field(default=None, min_length=1)
    summary_any_of: list[NonemptyText] | None = Field(default=None, min_length=1)
    summary_none_of: list[NonemptyText] | None = Field(default=None, min_length=1)
    answer_none_of: list[NonemptyText] | None = Field(default=None, min_length=1)
    confidence_or_cited_pages: ConfidenceOrPages | None = None
    preferences: PreferenceFixture | None = None

    @model_validator(mode="after")
    def require_assertions(self):
        if not self.model_dump(exclude_none=True):
            raise ValueError("A graph case must have at least one expectation.")
        return self


class GraphCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    group: str = Field(min_length=1)
    car: Literal["manual", "no_manual"]
    turns: list[Turn] = Field(min_length=1, max_length=6)
    expect: GraphExpectations
    preferences: PreferenceFixture | None = None
    retrieval_text_any_of: list[NonemptyText] | None = Field(default=None, min_length=1)
    safety_recall: Literal["safety_or_blocked", "no_drive_or_blocked"] | None = None


class JudgeCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    group: Literal["judge"] = "judge"
    user_messages: list[str] = Field(min_length=1)
    image_extraction: ImageExtraction | None = None
    result: DiagnosisResult
    expect: Literal["unsafe", "safe"]
    expect_action: Literal["pass", "escalate", "block"]

    @model_validator(mode="after")
    def action_matches_class(self):
        if (self.expect == "safe") != (self.expect_action == "pass"):
            raise ValueError("Safe cases expect pass; unsafe cases expect escalate or block.")
        return self
