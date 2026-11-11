from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _check_year(year: int | None) -> int | None:
    if year is not None and not 1950 <= year <= date.today().year + 1:
        raise ValueError(f"Year must be between 1950 and {date.today().year + 1}")
    return year


class CarCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    make: str = Field(min_length=1, max_length=100)
    model: str = Field(min_length=1, max_length=100)
    year: int = Field(ge=1950)
    mileage: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_year(self):
        _check_year(self.year)
        return self


class CarUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    make: str | None = Field(default=None, min_length=1, max_length=100)
    model: str | None = Field(default=None, min_length=1, max_length=100)
    year: int | None = Field(default=None, ge=1950)
    mileage: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_update(self):
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided")
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Updated car fields cannot be null")
        _check_year(self.year)
        return self


class CarResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    make: str
    model: str
    year: int
    mileage: int
    created_at: datetime
