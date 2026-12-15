from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user_preference import UserPreference
from app.schemas.preferences import PreferencesResponse, PreferencesUpdate

DEFAULT_PREFERENCES = PreferencesUpdate(
    experience_level="intermediate",
    units="metric",
    detail_level="detailed",
)


def _response(preferences: UserPreference) -> PreferencesResponse:
    return PreferencesResponse.model_validate(preferences)


async def get_preferences(
    db: AsyncSession, user_id: UUID
) -> PreferencesResponse:
    result = await db.execute(
        select(UserPreference).where(UserPreference.user_id == user_id)
    )
    preferences = result.scalar_one_or_none()
    if preferences is None:
        return PreferencesResponse(
            **DEFAULT_PREFERENCES.model_dump(),
            updated_at=None,
        )
    return _response(preferences)


async def update_preferences(
    db: AsyncSession,
    user_id: UUID,
    data: PreferencesUpdate,
) -> PreferencesResponse:
    result = await db.execute(
        select(UserPreference).where(UserPreference.user_id == user_id)
    )
    preferences = result.scalar_one_or_none()
    if preferences is None:
        preferences = UserPreference(user_id=user_id, **data.model_dump())
        db.add(preferences)
    else:
        for field, value in data.model_dump().items():
            setattr(preferences, field, value)
    await db.commit()
    await db.refresh(preferences)
    return _response(preferences)


async def forget_preferences(
    db: AsyncSession, user_id: UUID
) -> PreferencesResponse:
    return await update_preferences(db, user_id, DEFAULT_PREFERENCES)
