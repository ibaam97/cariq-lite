import pytest
from pydantic import ValidationError

from app.schemas.image import ImageExtraction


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


def test_unusable_image_confidence_is_limited():
    with pytest.raises(ValidationError, match="cannot have confidence above 30"):
        ImageExtraction.model_validate(image_extraction(quality="unusable"))


def test_visible_text_is_limited_to_100_characters():
    with pytest.raises(ValidationError):
        ImageExtraction.model_validate(image_extraction(visible_text=["x" * 101]))


def test_extraction_rejects_more_than_six_lights_or_ten_text_items():
    with pytest.raises(ValidationError):
        ImageExtraction.model_validate(
            image_extraction(warning_lights=[{"name": "ABS", "colour": "amber"}] * 7)
        )
    with pytest.raises(ValidationError):
        ImageExtraction.model_validate(
            image_extraction(visible_text=["message"] * 11)
        )
