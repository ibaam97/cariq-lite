import re
from typing import get_args

import pytest
from pydantic import ValidationError

from app.agent.image import IMAGE_EXTRACTION_PROMPT
from app.schemas.image import ImageExtraction, LightColour


def image_extraction(**overrides):
    values = {
        "image_type": "dashboard_warning",
        "warning_lights": [{"name": "ABS", "colour": "amber"}],
        "visible_text": ["Check brake system"],
        "observations": "An amber symbol is illuminated.",
        "quality": "good",
        "confidence": 80,
    }
    values.update(overrides)
    return values


def test_image_extraction_accepts_valid_dashboard_photo():
    result = ImageExtraction.model_validate(image_extraction())
    assert result.warning_lights[0].name == "ABS"


def test_unrelated_image_cannot_claim_warning_lights():
    with pytest.raises(ValidationError, match="cannot contain warning_lights"):
        ImageExtraction.model_validate(
            image_extraction(image_type="not_car_related")
        )


def test_unusable_image_confidence_is_capped():
    result = ImageExtraction.model_validate(image_extraction(quality="unusable"))
    assert result.confidence == 30


def test_visible_text_is_trimmed_to_ten_items_of_100_characters():
    result = ImageExtraction.model_validate(
        image_extraction(visible_text=["x" * 101] + [f"line {i}" for i in range(13)])
    )
    assert len(result.visible_text) == 10
    assert result.visible_text[0] == "x" * 100
    assert result.visible_text[-1] == "line 8"


def test_extraction_rejects_more_than_twenty_lights():
    with pytest.raises(ValidationError):
        ImageExtraction.model_validate(
            image_extraction(warning_lights=[{"name": "ABS", "colour": "amber"}] * 21)
        )


def test_photo_prompt_lists_every_colour_the_schema_accepts():
    rule = IMAGE_EXTRACTION_PROMPT.template.split("Give `colour` as exactly one of:")[1]
    allowed = rule.split(".")[0]

    assert set(re.findall(r"`(\w+)`", allowed)) == set(get_args(LightColour))
