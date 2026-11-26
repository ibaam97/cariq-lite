from pydantic import BaseModel

from app.core.errors import ErrorCode


class ErrorResponse(BaseModel):
    detail: str
    code: ErrorCode
    retryable: bool
