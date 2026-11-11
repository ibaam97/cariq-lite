from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_car_or_404
from app.core.db import get_db
from app.core.security import get_current_user
from app.models.car import Car
from app.models.user import User
from app.schemas.cars import CarCreate, CarResponse, CarUpdate
from app.services.cars import create_car, delete_car, list_cars, update_car

router = APIRouter(prefix="/cars", tags=["cars"])


@router.get("", response_model=list[CarResponse])
async def get_cars(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Car]:
    return await list_cars(db, user.id)


@router.post("", response_model=CarResponse, status_code=status.HTTP_201_CREATED)
async def post_car(
    data: CarCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Car:
    return await create_car(db, user.id, data)


@router.get("/{car_id}", response_model=CarResponse)
async def get_car(car: Annotated[Car, Depends(get_car_or_404)]) -> Car:
    return car


@router.patch("/{car_id}", response_model=CarResponse)
async def patch_car(
    car_id: UUID,
    data: CarUpdate,
    _: Annotated[Car, Depends(get_car_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Car:
    return await update_car(db, user.id, car_id, data)


@router.delete("/{car_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_car(
    car_id: UUID,
    _: Annotated[Car, Depends(get_car_or_404)],
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    await delete_car(db, user.id, car_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
