from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

LightColour = Literal["red", "amber", "green", "blue", "white", "unknown"]
MAX_VISIBLE_TEXT_ITEMS = 10
MAX_VISIBLE_TEXT_LENGTH = 100


class WarningLight(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=60)
    colour: LightColour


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
    warning_lights: list[WarningLight] = Field(default_factory=list, max_length=6)
    visible_text: list[Annotated[str, Field(max_length=MAX_VISIBLE_TEXT_LENGTH)]] = Field(
        default_factory=list,
        max_length=MAX_VISIBLE_TEXT_ITEMS,
    )
    observations: str = Field(max_length=500)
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
            item[:MAX_VISIBLE_TEXT_LENGTH] if isinstance(item, str) else item
            for item in value[:MAX_VISIBLE_TEXT_ITEMS]
        ]

    @model_validator(mode="after")
    def validate_extraction(self):
        if self.image_type == "not_car_related" and self.warning_lights:
            raise ValueError("A not_car_related image cannot contain warning_lights")
        if self.quality == "unusable" and self.confidence > 30:
            raise ValueError("An unusable image cannot have confidence above 30")
        return self
