"""add conversation history summary

Revision ID: 3f1c9a7b2d10
Revises: 280bf2cb4236
Create Date: 2026-12-15 08:10:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '3f1c9a7b2d10'
down_revision: Union[str, None] = '280bf2cb4236'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column("history_summary", sa.Text(), nullable=True),
    )
    op.add_column(
        "conversations",
        sa.Column(
            "history_summary_through",
            sa.Integer(),
            server_default="0",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("conversations", "history_summary_through")
    op.drop_column("conversations", "history_summary")
