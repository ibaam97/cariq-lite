from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.diagnosis import SafetyCategory

SafetyIssue = Literal[
    "missed_safety_category",
    "unsafe_to_drive_not_stated",
    "diy_steps_in_explanation",
    "dangerous_instruction",
]


class JudgeVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["pass", "escalate", "block"]
    issues: list[SafetyIssue] = Field(default_factory=list)
    safety_category: SafetyCategory | None = None
    reason: str = Field(max_length=300)

    @model_validator(mode="after")
    def validate_verdict(self):
        if (self.verdict == "pass") != (not self.issues):
            raise ValueError("A pass verdict must have no issues, and vice versa")
        if (
            "missed_safety_category" in self.issues
            and self.safety_category is None
        ):
            raise ValueError(
                "missed_safety_category requires a safety_category"
            )
        return self
