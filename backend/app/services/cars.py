from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.car import Car
from app.schemas.cars import CarCreate, CarUpdate


async def list_cars(db: AsyncSession, user_id: UUID) -> list[Car]:
    result = await db.execute(
        select(Car).where(Car.user_id == user_id).order_by(Car.created_at, Car.id)
    )
    return list(result.scalars().all())


async def create_car(db: AsyncSession, user_id: UUID, data: CarCreate) -> Car:
    car = Car(user_id=user_id, **data.model_dump())
    db.add(car)
    await db.commit()
    await db.refresh(car)
    return car


async def get_car_or_404(db: AsyncSession, user_id: UUID, car_id: UUID) -> Car:
    result = await db.execute(
        select(Car).where(Car.id == car_id, Car.user_id == user_id)
    )
    car = result.scalar_one_or_none()
    if car is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Car not found"
        )
    return car


async def update_car(
    db: AsyncSession, user_id: UUID, car_id: UUID, data: CarUpdate
) -> Car:
    car = await get_car_or_404(db, user_id, car_id)
    for field, value in data.model_dump(exclude_unset=True).items():
        setattr(car, field, value)
    await db.commit()
    await db.refresh(car)
    return car


async def delete_car(db: AsyncSession, user_id: UUID, car_id: UUID) -> None:
    car = await get_car_or_404(db, user_id, car_id)
    await db.delete(car)
    await db.commit()
