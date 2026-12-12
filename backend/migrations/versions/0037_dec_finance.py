"""December scope L5 (finance): GST split stored on invoices and their lines

Revision ID: 0037
Revises: 0035
Create Date: 2026-12-12 00:00:00+00:00

- ``finance_invoice`` gains ``gst_treatment`` (intra_state | inter_state | export), the supplier's and the place of
  supply's GST state codes, ``cgst_amount`` / ``sgst_amount`` / ``igst_amount`` and ``gst_flags`` (a state was
  missing); ``finance_invoice_line`` gains the per-line CGST / SGST / IGST. CHECKs: the split sums to the tax, an
  intra-state invoice has no IGST and an inter-state or export invoice no CGST / SGST.
- The new invoice columns join the issued-frozen trigger (they are written in the issue transaction, before the
  status changes, and never again). Invoices issued before this revision keep NULLs; reads compute their split live.
- Invoice numbering follows the ``finance_invoicing`` company setting (no schema change: the setting re-points the
  existing ``finance.invoice`` document sequence).
Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L5)
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from migrations import helpers

revision: str = "0037"
down_revision: str | Sequence[str] | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TREATMENTS = ("intra_state", "inter_state", "export")
#: 0026's frozen list plus the GST columns
ISSUED_FROZEN_BEFORE = (
    "document_number", "document_date", "party_id", "currency", "subtotal_amount", "tax_amount", "total_amount",
    "due_date", "status", "tax_profile_id", "doc_type", "original_invoice_id",
)
GST_COLUMNS = (
    "gst_treatment", "supplier_state_code", "place_of_supply_code", "cgst_amount", "sgst_amount", "igst_amount",
    "gst_flags",
)


def _frozen_trigger(columns: Sequence[str]) -> None:
    frozen = "\n".join(
        f"""        IF NEW."{c}" IS DISTINCT FROM OLD."{c}" THEN
            RAISE EXCEPTION 'finance_invoice.{c} is frozen once issued' USING ERRCODE = 'integrity_constraint_violation';
        END IF;"""
        for c in columns
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION lk_finance_invoice_issued_frozen() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.status = 'issued' THEN
{frozen}
            END IF;
            RETURN NEW;
        END $$;
        """
    )


def upgrade() -> None:
    money = sa.Numeric(precision=18, scale=4)
    op.add_column("finance_invoice", sa.Column("gst_treatment", sa.String(length=20), nullable=True))
    op.add_column("finance_invoice", sa.Column("supplier_state_code", sa.String(length=2), nullable=True))
    op.add_column("finance_invoice", sa.Column("place_of_supply_code", sa.String(length=2), nullable=True))
    op.add_column("finance_invoice", sa.Column("cgst_amount", money, nullable=True))
    op.add_column("finance_invoice", sa.Column("sgst_amount", money, nullable=True))
    op.add_column("finance_invoice", sa.Column("igst_amount", money, nullable=True))
    op.add_column(
        "finance_invoice",
        sa.Column("gst_flags", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.alter_column("finance_invoice", "gst_flags", server_default=None)
    helpers.enum_check("finance_invoice", "gst_treatment", TREATMENTS)
    op.create_check_constraint(
        "gst_split_sums",
        "finance_invoice",
        "gst_treatment IS NULL OR tax_amount IS NULL OR "
        "(COALESCE(cgst_amount, 0) + COALESCE(sgst_amount, 0) + COALESCE(igst_amount, 0) = tax_amount "
        "AND (gst_treatment = 'intra_state' OR (COALESCE(cgst_amount, 0) = 0 AND COALESCE(sgst_amount, 0) = 0)) "
        "AND (gst_treatment <> 'intra_state' OR COALESCE(igst_amount, 0) = 0))",
    )

    op.add_column("finance_invoice_line", sa.Column("cgst_amount", money, nullable=True))
    op.add_column("finance_invoice_line", sa.Column("sgst_amount", money, nullable=True))
    op.add_column("finance_invoice_line", sa.Column("igst_amount", money, nullable=True))
    op.create_check_constraint(
        "gst_split_sums",
        "finance_invoice_line",
        "(cgst_amount IS NULL AND sgst_amount IS NULL AND igst_amount IS NULL) OR "
        "(tax_amount IS NOT NULL AND COALESCE(cgst_amount, 0) + COALESCE(sgst_amount, 0) + COALESCE(igst_amount, 0) = tax_amount)",
    )
    _frozen_trigger((*ISSUED_FROZEN_BEFORE, *GST_COLUMNS))


def downgrade() -> None:
    _frozen_trigger(ISSUED_FROZEN_BEFORE)
    op.drop_constraint(op.f("ck_finance_invoice_line_gst_split_sums"), "finance_invoice_line", type_="check")
    for column in ("igst_amount", "sgst_amount", "cgst_amount"):
        op.drop_column("finance_invoice_line", column)
    op.drop_constraint(op.f("ck_finance_invoice_gst_split_sums"), "finance_invoice", type_="check")
    op.drop_constraint(op.f("ck_finance_invoice_gst_treatment_values"), "finance_invoice", type_="check")
    for column in reversed(GST_COLUMNS):
        op.drop_column("finance_invoice", column)
