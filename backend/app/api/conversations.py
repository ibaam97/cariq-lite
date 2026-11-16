from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_car_or_404, get_conversation_or_404
from app.core.db import get_db
from app.core.security import get_current_user
from app.models.car import Car
from app.models.conversation import Conversation
from app.models.user import User
from app.schemas.conversations import (
    BlockedTurnResponse,
    ConversationCreateResponse,
    ConversationResponse,
    DiagnosisTurnResponse,
    QuestionResponse,
)
from app.services.conversations import (
    DiagnosisFailedError,
    create_conversation,
    get_conversation,
    submit_message,
)

router = APIRouter(tags=["conversations"])


@router.post(
    "/cars/{car_id}/conversations",
    response_model=ConversationCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_conversation(
    car_id: UUID,
    _: Annotated[Car, Depends(get_car_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Conversation:
    return await create_conversation(db, user.id, car_id)


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=QuestionResponse | DiagnosisTurnResponse | BlockedTurnResponse,
)
async def post_message(
    conversation_id: UUID,
    content: Annotated[str, Form(min_length=1, max_length=2000)],
    _: Annotated[Conversation, Depends(get_conversation_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    image: Annotated[UploadFile | None, File()] = None,
):
    try:
        return await submit_message(db, user.id, conversation_id, content, image)
    except DiagnosisFailedError:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": "Could not produce a valid diagnosis",
                "retryable": True,
            },
        )


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationResponse,
)
async def get_conversation_route(
    conversation_id: UUID,
    _: Annotated[Conversation, Depends(get_conversation_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> dict:
    return await get_conversation(db, user.id, conversation_id)
