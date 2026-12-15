from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Uuid, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class UserPreference(Base):
    __tablename__ = "user_preferences"
    __table_args__ = (
        CheckConstraint(
            "experience_level IN ('beginner', 'intermediate', 'expert')",
            name="ck_user_preferences_experience_level",
        ),
        CheckConstraint(
            "units IN ('metric', 'imperial')",
            name="ck_user_preferences_units",
        ),
        CheckConstraint(
            "detail_level IN ('brief', 'detailed')",
            name="ck_user_preferences_detail_level",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    experience_level: Mapped[Literal["beginner", "intermediate", "expert"]] = (
        mapped_column(
            String(20),
            nullable=False,
            default="intermediate",
            server_default="intermediate",
        )
    )
    units: Mapped[Literal["metric", "imperial"]] = mapped_column(
        String(12), nullable=False, default="metric", server_default="metric"
    )
    detail_level: Mapped[Literal["brief", "detailed"]] = mapped_column(
        String(12), nullable=False, default="detailed", server_default="detailed"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    user: Mapped["User"] = relationship(back_populates="preferences")
