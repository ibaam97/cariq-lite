import warnings
from io import BytesIO

from fastapi import status
from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.errors import AppError, ErrorCode

MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_SIDE = 1568
IMAGE_TOO_LARGE_DETAIL = "Image must be 5 MB or smaller."
INVALID_IMAGE_DETAIL = "A valid JPEG, PNG, or WEBP image is required."


def _supported_image_signature(content: bytes) -> bool:
    return (
        content.startswith(b"\xff\xd8\xff")
        or content.startswith(b"\x89PNG\r\n\x1a\n")
        or (
            len(content) >= 12
            and content[:4] == b"RIFF"
            and content[8:12] == b"WEBP"
        )
    )


def process_image_bytes(content: bytes) -> bytes:
    if len(content) > MAX_IMAGE_BYTES:
        raise AppError(
            status.HTTP_413_CONTENT_TOO_LARGE,
            ErrorCode.IMAGE_TOO_LARGE,
            IMAGE_TOO_LARGE_DETAIL,
        )
    if not _supported_image_signature(content):
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            ErrorCode.IMAGE_INVALID,
            INVALID_IMAGE_DETAIL,
        )

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content)) as candidate:
                candidate.verify()

            with Image.open(BytesIO(content)) as opened:
                image = ImageOps.exif_transpose(opened)
                image.thumbnail(
                    (MAX_IMAGE_SIDE, MAX_IMAGE_SIDE),
                    Image.Resampling.LANCZOS,
                )
                normalized = image.convert("RGB")
                output = BytesIO()
                normalized.save(output, format="JPEG", quality=85)
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        UnidentifiedImageError,
        ValueError,
    ):
        raise AppError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            ErrorCode.IMAGE_INVALID,
            INVALID_IMAGE_DETAIL,
        ) from None
    return output.getvalue()
