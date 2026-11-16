from io import BytesIO

import pytest
from fastapi import HTTPException
from PIL import Image

from app.services.images import MAX_IMAGE_BYTES, MAX_IMAGE_SIDE, process_image_bytes


def make_image(
    image_format="JPEG",
    size=(64, 64),
    *,
    exif=None,
):
    image = Image.new("RGB", size, color=(20, 40, 60))
    output = BytesIO()
    image.save(output, format=image_format, exif=exif or b"")
    return output.getvalue()


def test_image_magic_bytes_are_required_even_if_filename_says_jpeg():
    with pytest.raises(HTTPException) as error:
        process_image_bytes(b"%PDF-1.7 not actually a JPEG")

    assert error.value.status_code == 422


def test_image_size_limit_is_checked_before_decode():
    oversized = b"\xff\xd8\xff" + b"x" * MAX_IMAGE_BYTES

    with pytest.raises(HTTPException) as error:
        process_image_bytes(oversized)

    assert error.value.status_code == 413


def test_png_and_webp_are_normalized_to_jpeg():
    for image_format in ("PNG", "WEBP"):
        processed = process_image_bytes(make_image(image_format))
        assert processed.startswith(b"\xff\xd8\xff")


def test_processed_image_is_resized_and_has_no_exif():
    exif = Image.Exif()
    exif[0x010E] = "location metadata"
    original = make_image("JPEG", size=(4000, 2000), exif=exif)

    processed = process_image_bytes(original)

    with Image.open(BytesIO(processed)) as result:
        assert max(result.size) <= MAX_IMAGE_SIDE
        assert result.format == "JPEG"
        assert not result.getexif()


def test_exif_orientation_is_applied_before_reencoding():
    exif = Image.Exif()
    exif[0x0112] = 6
    original = make_image("JPEG", size=(120, 60), exif=exif)

    processed = process_image_bytes(original)

    with Image.open(BytesIO(processed)) as result:
        assert result.size == (60, 120)
        assert not result.getexif()


def test_decompression_bomb_warning_is_rejected(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)

    with pytest.raises(HTTPException) as error:
        process_image_bytes(make_image(size=(20, 20)))

    assert error.value.status_code == 422
