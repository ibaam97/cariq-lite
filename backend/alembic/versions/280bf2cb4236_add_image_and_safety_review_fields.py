"""add image and safety review fields

Revision ID: 280bf2cb4236
Revises: 082fc76640ff
Create Date: 2026-11-13 12:53:20.146377
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = '280bf2cb4236'
down_revision: Union[str, None] = '082fc76640ff'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column(
            "image_extraction",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "diagnosis_results",
        sa.Column("status", sa.String(length=16), server_default="ok", nullable=False),
    )
    op.execute("UPDATE diagnosis_results SET status = 'flagged' WHERE needs_review")
    op.add_column(
        "diagnosis_results",
        sa.Column("judge_prompt_version", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "diagnosis_results",
        sa.Column("judge_prompt_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "diagnosis_results",
        sa.Column(
            "safety_filter_matches",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_diagnosis_results_status",
        "diagnosis_results",
        "status IN ('ok', 'flagged', 'blocked')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_diagnosis_results_status",
        "diagnosis_results",
        type_="check",
    )
    op.drop_column("diagnosis_results", "safety_filter_matches")
    op.drop_column("diagnosis_results", "judge_prompt_hash")
    op.drop_column("diagnosis_results", "judge_prompt_version")
    op.drop_column("diagnosis_results", "status")
    op.drop_column("messages", "image_extraction")
