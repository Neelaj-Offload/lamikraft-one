"""Catalogue media inbox: image bytes waiting for the worker to file them

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-15 00:00:00+00:00

``catalogue_media_inbox`` holds pictures that arrive inside a spreadsheet (the catalogue workbook's embedded product
pictures) until the ``catalogue.fetch_url_images`` job stores them through the file store, which only the server can
write to, and attaches them to each product in ``product_ids``. A row is deleted once filed; ``error`` keeps the
reason when the bytes are refused (not an image). One row per content (``sha256``), however many products use it.
``catalogue_product_media.source_kind`` gains ``import_file`` for media filed from the inbox.

Spec: docs/superpowers/specs/2026-12-14-marketplace-catalogue-go-live-design.md
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from migrations import helpers

revision: str = "0041"
down_revision: str | Sequence[str] | None = "0040"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "catalogue_media_inbox"
MEDIA = "catalogue_product_media"
KINDS = ("upload", "import_url", "import_reference", "migration")


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("product_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("content", sa.LargeBinary(), nullable=False),
        sa.Column("alt_text", sa.String(500), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name=op.f(f"fk_{T}_company_id_company"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{T}")),
        sa.UniqueConstraint("company_id", "sha256", name="uq_catalogue_media_inbox_content"),
        sa.CheckConstraint("octet_length(content) <= 15728640", name=op.f(f"ck_{T}_content_size")),
    )
    op.create_index(op.f(f"ix_{T}_company_id"), T, ["company_id"])
    helpers.enable_tenant_rls(T)
    helpers.grant_app(T)
    op.drop_constraint(op.f(f"ck_{MEDIA}_source_kind_values"), MEDIA, type_="check")
    op.create_check_constraint("source_kind_values", MEDIA, _in((*KINDS, "import_file")))


def _in(values: tuple[str, ...]) -> str:
    return "source_kind IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def downgrade() -> None:
    op.drop_table(T)
    # RLS is forced: each company's rows are written under its own app.company_id
    op.execute(
        f"""
        DO $$
        DECLARE c record;
        BEGIN
            FOR c IN SELECT id FROM company LOOP
                PERFORM set_config('app.company_id', c.id::text, true);
                UPDATE {MEDIA} SET source_kind = 'upload' WHERE company_id = c.id AND source_kind = 'import_file';
            END LOOP;
            PERFORM set_config('app.company_id', '', true);
        END $$;
        """
    )
    op.drop_constraint(op.f(f"ck_{MEDIA}_source_kind_values"), MEDIA, type_="check")
    op.create_check_constraint("source_kind_values", MEDIA, _in(KINDS))
