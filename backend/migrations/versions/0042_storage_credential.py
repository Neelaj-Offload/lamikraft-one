"""File store credentials shared by the worker with the API

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-16 00:00:00+00:00

On Vercel the worker daemon receives the ``AWS_*`` variables but the API container does not, so the API could not
read or write the file store (every picture failed with ``NoCredentialsError``). ``files_storage_credential`` holds
the S3 key sealed with ``LK_DATA_ENCRYPTION_KEYS`` (AES-GCM, bound to its purpose); the worker writes it at start and
the API reads it when its own environment has none. A platform table (one row per store), not a tenant table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations import helpers

revision: str = "0042"
down_revision: str | Sequence[str] | None = "0041"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "files_storage_credential"


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("key_id", sa.String(40), nullable=False),
        sa.Column("blob", sa.LargeBinary(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f(f"pk_{T}")),
    )
    helpers.grant_app(T, "SELECT, INSERT, UPDATE")


def downgrade() -> None:
    op.drop_table(T)
