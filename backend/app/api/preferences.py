from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.security import get_current_user
from app.models.user import User
from app.schemas.preferences import PreferencesResponse, PreferencesUpdate
from app.services.preferences import (
    forget_preferences,
    get_preferences,
    update_preferences,
)

router = APIRouter(prefix="/me", tags=["preferences"])


@router.get("/preferences", response_model=PreferencesResponse)
async def read_preferences(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PreferencesResponse:
    return await get_preferences(db, user.id)


@router.put("/preferences", response_model=PreferencesResponse)
async def put_preferences(
    data: PreferencesUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PreferencesResponse:
    return await update_preferences(db, user.id, data)


@router.post("/preferences/forget", response_model=PreferencesResponse)
async def post_forget_preferences(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> PreferencesResponse:
    return await forget_preferences(db, user.id)
