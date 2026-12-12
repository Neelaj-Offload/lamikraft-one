"""December scope L3: exhibition challans and job-work conversions

Revision ID: 0036
Revises: 0034
Create Date: 2026-12-12 00:00:00+00:00

- ``challans_challan.purpose`` (NULL or ``exhibition``) with ``exhibition_name``, ``exhibition_starts_on`` and
  ``exhibition_ends_on``: an exhibition challan is a returnable Transfer into a warehouse's EXHIB location; returning
  it moves the stock back and closes it.
- ``challans_challan_line.converted_qty``: the part of a job-work line the vendor converted (consumed against the
  job-work receipt); ``returned_qty + converted_qty <= quantity``.
- ``challans_conversion``: one row per recorded conversion (append-only), the source of its consume posting
  (holding at the vendor -> production).

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L3)
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from migrations import helpers

revision: str = "0036"
down_revision: str | Sequence[str] | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "challans_challan"
L = "challans_challan_line"
C = "challans_conversion"


def upgrade() -> None:
    # ---- exhibition challans ---------------------------------------------------------------------------------------
    op.add_column(T, sa.Column("purpose", sa.String(20), nullable=True))
    op.add_column(T, sa.Column("exhibition_name", sa.String(200), nullable=True))
    op.add_column(T, sa.Column("exhibition_starts_on", sa.Date(), nullable=True))
    op.add_column(T, sa.Column("exhibition_ends_on", sa.Date(), nullable=True))
    op.create_check_constraint("purpose_values", T, "purpose IS NULL OR purpose IN ('exhibition')")
    op.create_check_constraint(
        "exhibition_shape",
        T,
        "purpose IS DISTINCT FROM 'exhibition' OR (challan_type = 'transfer' AND return_type = 'returnable' "
        "AND destination_type = 'warehouse' AND exhibition_name IS NOT NULL AND btrim(exhibition_name) <> '')",
    )
    op.create_check_constraint(
        "exhibition_dates_order",
        T,
        "exhibition_starts_on IS NULL OR exhibition_ends_on IS NULL OR exhibition_ends_on >= exhibition_starts_on",
    )
    op.create_index("ix_challans_challan_purpose", T, ["company_id", "purpose"])

    # ---- job-work conversions --------------------------------------------------------------------------------------
    op.add_column(L, sa.Column("converted_qty", sa.Numeric(18, 6), nullable=False, server_default="0"))
    op.drop_constraint(op.f("ck_challans_challan_line_returned_within_quantity"), L, type_="check")
    op.create_check_constraint(
        "returned_within_quantity",
        L,
        "returned_qty >= 0 AND converted_qty >= 0 AND returned_qty + converted_qty <= quantity",
    )
    op.create_table(
        C,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("challan_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(120), nullable=False),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("posting_id", sa.Uuid(), nullable=True),
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name=op.f(f"fk_{C}_company_id_company"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["challan_id"],
            ["challans_challan.id"],
            name=op.f(f"fk_{C}_challan_id_challans_challan"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["posting_id"],
            ["inventory_stock_posting.id"],
            name=op.f(f"fk_{C}_posting_id_inventory_stock_posting"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["app_user.id"], name=op.f(f"fk_{C}_created_by_app_user"), ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{C}")),
        sa.CheckConstraint("btrim(reference) <> ''", name=op.f(f"ck_{C}_reference_not_blank")),
    )
    op.create_index(op.f(f"ix_{C}_company_id"), C, ["company_id"])
    op.create_index("ix_challans_conversion_challan", C, ["company_id", "challan_id", "created_at"])
    helpers.enable_tenant_rls(C)
    helpers.grant_app(C)
    helpers.append_only(C)


def downgrade() -> None:
    op.drop_table(C)
    op.drop_constraint(op.f("ck_challans_challan_line_returned_within_quantity"), L, type_="check")
    op.create_check_constraint(
        "returned_within_quantity", L, "returned_qty >= 0 AND returned_qty <= quantity"
    )
    op.drop_column(L, "converted_qty")
    op.drop_index("ix_challans_challan_purpose", table_name=T)
    for name in ("exhibition_dates_order", "exhibition_shape", "purpose_values"):
        op.drop_constraint(op.f(f"ck_{T}_{name}"), T, type_="check")
    for column in ("exhibition_ends_on", "exhibition_starts_on", "exhibition_name", "purpose"):
        op.drop_column(T, column)
