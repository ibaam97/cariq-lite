from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, UploadFile, status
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
from app.schemas.errors import ErrorResponse
from app.services.conversations import (
    create_conversation,
    get_conversation,
    run_turn,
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
    responses={
        code: {"model": ErrorResponse}
        for code in (
            status.HTTP_409_CONFLICT,
            status.HTTP_413_CONTENT_TOO_LARGE,
            status.HTTP_502_BAD_GATEWAY,
            status.HTTP_503_SERVICE_UNAVAILABLE,
            status.HTTP_504_GATEWAY_TIMEOUT,
        )
    },
)
async def post_message(
    conversation_id: UUID,
    content: Annotated[str, Form(min_length=1, max_length=2000)],
    _: Annotated[Conversation, Depends(get_conversation_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    image: Annotated[UploadFile | None, File()] = None,
):
    return await run_turn(db, user.id, conversation_id, content, image)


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
