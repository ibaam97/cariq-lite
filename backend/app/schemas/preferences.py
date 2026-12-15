from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class PreferencesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    experience_level: Literal["beginner", "intermediate", "expert"]
    units: Literal["metric", "imperial"]
    detail_level: Literal["brief", "detailed"]


class PreferencesResponse(PreferencesUpdate):
    model_config = ConfigDict(from_attributes=True)

    updated_at: datetime | None
