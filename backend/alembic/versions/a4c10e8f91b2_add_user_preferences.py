"""add user preferences

Revision ID: a4c10e8f91b2
Revises: 5b7d2c4e9a01
Create Date: 2026-12-16 10:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "a4c10e8f91b2"
down_revision: Union[str, None] = "5b7d2c4e9a01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_preferences",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column(
            "experience_level",
            sa.String(length=20),
            server_default="intermediate",
            nullable=False,
        ),
        sa.Column(
            "units",
            sa.String(length=12),
            server_default="metric",
            nullable=False,
        ),
        sa.Column(
            "detail_level",
            sa.String(length=12),
            server_default="detailed",
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "experience_level IN ('beginner', 'intermediate', 'expert')",
            name="ck_user_preferences_experience_level",
        ),
        sa.CheckConstraint(
            "units IN ('metric', 'imperial')",
            name="ck_user_preferences_units",
        ),
        sa.CheckConstraint(
            "detail_level IN ('brief', 'detailed')",
            name="ck_user_preferences_detail_level",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    op.drop_table("user_preferences")
