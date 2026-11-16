from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

LightColour = Literal["red", "amber", "green", "blue", "white", "unknown"]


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
    visible_text: list[Annotated[str, Field(max_length=100)]] = Field(
        default_factory=list,
        max_length=10,
    )
    observations: str = Field(max_length=500)
    quality: Literal["good", "poor", "unusable"]
    confidence: int = Field(ge=0, le=100)

    @model_validator(mode="after")
    def validate_extraction(self):
        if self.image_type == "not_car_related" and self.warning_lights:
            raise ValueError("A not_car_related image cannot contain warning_lights")
        if self.quality == "unusable" and self.confidence > 30:
            raise ValueError("An unusable image cannot have confidence above 30")
        return self
