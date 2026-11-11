from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.security import get_current_user
from app.models.car import Car
from app.models.user import User
from app.services.cars import get_car_or_404 as fetch_car_or_404


async def get_car_or_404(
    car_id: UUID,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Car:
    return await fetch_car_or_404(db, user.id, car_id)
