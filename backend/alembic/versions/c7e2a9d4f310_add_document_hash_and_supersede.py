"""stage 9: document content hash, supersede and ingestion retries

Revision ID: c7e2a9d4f310
Revises: a4c10e8f91b2
Create Date: 2026-12-16
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c7e2a9d4f310"
down_revision: Union[str, None] = "a4c10e8f91b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("content_sha256", sa.String(length=64), nullable=True))
    op.add_column(
        "documents",
        sa.Column("ingestion_retries", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "documents", sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_documents_car_sha256", "documents", ["car_id", "content_sha256"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_documents_car_sha256", table_name="documents")
    op.drop_column("documents", "superseded_at")
    op.drop_column("documents", "ingestion_retries")
    op.drop_column("documents", "content_sha256")
