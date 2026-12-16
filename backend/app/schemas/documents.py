from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    car_id: UUID
    filename: str
    status: Literal["pending", "ready", "failed", "superseded"]
    ingestion_job_id: str | None
    error: str | None
    superseded_at: datetime | None = None
    created_at: datetime
