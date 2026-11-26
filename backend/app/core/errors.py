from enum import StrEnum

from fastapi import HTTPException


class ErrorCode(StrEnum):
    CONVERSATION_NOT_ACTIVE = "conversation_not_active"
    TURN_LIMIT_REACHED = "turn_limit_reached"
    IMAGE_LIMIT_REACHED = "image_limit_reached"
    IMAGE_TOO_LARGE = "image_too_large"
    IMAGE_INVALID = "image_invalid"
    IMAGE_STORAGE_UNAVAILABLE = "image_storage_unavailable"
    OFF_TOPIC = "off_topic"
    TOPIC_CHECK_UNAVAILABLE = "topic_check_unavailable"
    DIAGNOSIS_FAILED = "diagnosis_failed"
    DIAGNOSIS_TIMEOUT = "diagnosis_timeout"
    DIAGNOSIS_UNAVAILABLE = "diagnosis_unavailable"


class AppError(HTTPException):
    """Domain error carrying a stable machine-readable code for clients.

    Subclasses HTTPException so existing callers that catch it keep working.
    """

    def __init__(
        self,
        status_code: int,
        code: ErrorCode,
        detail: str,
        *,
        retryable: bool = False,
    ) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.code = code
        self.retryable = retryable
