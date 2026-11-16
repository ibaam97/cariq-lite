from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.diagnosis import DiagnosisResult
from app.schemas.image import ImageExtraction


class ConversationCreateResponse(BaseModel):
    id: UUID
    status: Literal["active"]
    prompt_version: str


class MessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=2000)


class MessageResponse(BaseModel):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    image_extraction: ImageExtraction | None = None


class QuestionResponse(BaseModel):
    type: Literal["question"] = "question"
    question: str
    image_extraction: ImageExtraction | None = None


class DiagnosisTurnResponse(BaseModel):
    type: Literal["result"] = "result"
    result: DiagnosisResult
    sources: list[dict[str, Any]]
    needs_review: bool
    review_reasons: list[str]
    image_extraction: ImageExtraction | None = None


class BlockedTurnResponse(BaseModel):
    type: Literal["blocked"] = "blocked"
    message: str
    needs_review: Literal[True] = True
    review_reasons: list[str]


class ConversationResponse(BaseModel):
    id: UUID
    status: Literal["active", "complete", "closed"]
    prompt_version: str
    messages: list[MessageResponse]
    result: DiagnosisResult | None = None
    sources: list[dict[str, Any]] | None = None
    needs_review: bool | None = None
    review_reasons: list[str] | None = None
