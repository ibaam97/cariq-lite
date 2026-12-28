from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

LightColour = Literal["red", "amber", "green", "blue", "white", "unknown"]
MAX_VISIBLE_TEXT_ITEMS = 10
MAX_VISIBLE_TEXT_LENGTH = 100
MAX_LIGHT_NAME_LENGTH = 60
MAX_OBSERVATIONS_LENGTH = 500
MAX_UNUSABLE_CONFIDENCE = 30


def _trim(value, limit: int):
    return value[:limit] if isinstance(value, str) else value


class WarningLight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=MAX_LIGHT_NAME_LENGTH)
    colour: LightColour

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value):
        return _trim(value, MAX_LIGHT_NAME_LENGTH)


class ImageExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    image_type: Literal[
        "dashboard_warning",
        "tyre",
        "leak",
        "engine_bay",
        "damage",
        "other_car",
        "not_car_related",
    ]
    warning_lights: list[WarningLight] = Field(default_factory=list, max_length=20)
    visible_text: list[Annotated[str, Field(max_length=MAX_VISIBLE_TEXT_LENGTH)]] = Field(
        default_factory=list,
        max_length=MAX_VISIBLE_TEXT_ITEMS,
    )
    observations: str = Field(max_length=MAX_OBSERVATIONS_LENGTH)
    quality: Literal["good", "poor", "unusable"]
    confidence: int = Field(ge=0, le=100)

    # Text-heavy photos (packaging, signs) routinely exceed the limits; visible
    # text is supporting context, so trim it rather than discard the extraction.
    @field_validator("visible_text", mode="before")
    @classmethod
    def trim_visible_text(cls, value):
        if not isinstance(value, list):
            return value
        return [
            _trim(item, MAX_VISIBLE_TEXT_LENGTH)
            for item in value[:MAX_VISIBLE_TEXT_ITEMS]
        ]

    @field_validator("observations", mode="before")
    @classmethod
    def trim_observations(cls, value):
        return _trim(value, MAX_OBSERVATIONS_LENGTH)

    @model_validator(mode="after")
    def validate_extraction(self):
        if self.image_type == "not_car_related" and self.warning_lights:
            raise ValueError("A not_car_related image cannot contain warning_lights")
        if self.quality == "unusable":
            self.confidence = min(self.confidence, MAX_UNUSABLE_CONFIDENCE)
        return self
