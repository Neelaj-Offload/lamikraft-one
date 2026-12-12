"""December scope L4: billing entities on purchase orders, line description and photo, vendor payments

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-12 00:00:00+00:00

- ``procurement_purchase_order.billing_entity_code`` (the ``billing_entities`` company setting; NULL when the company
  has none), indexed for the per-entity tabs;
- ``procurement_purchase_order_line.description`` (long text, at most 4000 characters) and ``photo_file_id``
  (``file_object``);
- ``procurement_vendor_bill.paid_amount`` / ``payment_status`` (unpaid, part_paid, paid) from its allocations;
- ``procurement_vendor_payment`` (``VP-YYYY-NNNN``) and ``procurement_vendor_payment_allocation`` (a bill or, for an
  advance, a purchase order): append-only tenant tables with forced RLS (a recorded payment is never changed).
Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L4)
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations import helpers

revision: str = "0035"
down_revision: str | Sequence[str] | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENCIES = "('INR', 'EUR', 'USD', 'GBP')"
PAYMENT_STATUSES = ("unpaid", "part_paid", "paid")
PAYMENT_MODES = ("bank_transfer", "cheque", "upi", "cash", "other")
PO = "procurement_purchase_order"
LINE = "procurement_purchase_order_line"
BILL = "procurement_vendor_bill"
PAYMENT = "procurement_vendor_payment"
ALLOCATION = "procurement_vendor_payment_allocation"


def _tenant(table: str) -> list:  # type: ignore[type-arg]
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], name=op.f(f"fk_{table}_company_id_company"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["app_user.id"], name=op.f(f"fk_{table}_created_by_app_user"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["app_user.id"], name=op.f(f"fk_{table}_updated_by_app_user"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    ]


def upgrade() -> None:
    # ---- purchase orders: billing entity -----------------------------------------------------------------------
    op.add_column(PO, sa.Column("billing_entity_code", sa.String(20), nullable=True))
    op.create_index("ix_procurement_purchase_order_entity", PO, ["company_id", "billing_entity_code"])

    # ---- purchase order lines: description and photo -------------------------------------------------------------
    op.add_column(LINE, sa.Column("description", sa.Text(), nullable=True))
    op.add_column(LINE, sa.Column("photo_file_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f(f"fk_{LINE}_photo_file_id_file_object"), LINE, "file_object", ["photo_file_id"], ["id"], ondelete="RESTRICT"
    )
    op.create_check_constraint(
        op.f(f"ck_{LINE}_description_length"), LINE, "description IS NULL OR length(description) <= 4000"
    )

    # ---- vendor bills: payment state ------------------------------------------------------------------------------
    op.add_column(BILL, sa.Column("paid_amount", sa.Numeric(18, 4), nullable=False, server_default="0"))
    op.add_column(BILL, sa.Column("payment_status", sa.String(20), nullable=False, server_default="unpaid"))
    op.alter_column(BILL, "paid_amount", server_default=None)
    op.alter_column(BILL, "payment_status", server_default=None)
    helpers.enum_check(BILL, "payment_status", PAYMENT_STATUSES, name=op.f(f"ck_{BILL}_payment_status_values"))
    op.create_check_constraint(
        op.f(f"ck_{BILL}_paid_within_total"), BILL, "paid_amount >= 0 AND paid_amount <= total_amount"
    )
    op.create_index("ix_procurement_vendor_bill_payment", BILL, ["company_id", "payment_status"])

    # ---- vendor payments and allocations --------------------------------------------------------------------------
    op.create_table(
        PAYMENT,
        sa.Column("payment_number", sa.String(20), nullable=False),
        sa.Column("vendor_party_id", sa.Uuid(), nullable=False),
        sa.Column("billing_entity_code", sa.String(20), nullable=True),
        sa.Column("payment_date", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("reference", sa.String(120), nullable=True),
        sa.Column("note", sa.String(1000), nullable=True),
        *_tenant(PAYMENT),
        sa.ForeignKeyConstraint(["vendor_party_id"], ["parties_party.id"],
                                name=op.f(f"fk_{PAYMENT}_vendor_party_id_parties_party"), ondelete="RESTRICT"),
        sa.UniqueConstraint("company_id", "payment_number", name="uq_procurement_vendor_payment_number"),
        sa.CheckConstraint("payment_number ~ '^VP-[0-9]{4}-[0-9]{4,}$'", name=op.f(f"ck_{PAYMENT}_payment_number_format")),
        sa.CheckConstraint(f"currency IN {CURRENCIES}", name=op.f(f"ck_{PAYMENT}_currency_enabled")),
        sa.CheckConstraint("amount > 0", name=op.f(f"ck_{PAYMENT}_amount_positive")),
        sa.CheckConstraint(
            "mode IN (" + ", ".join(f"'{m}'" for m in PAYMENT_MODES) + ")", name=op.f(f"ck_{PAYMENT}_mode_values")
        ),
    )
    op.create_index("ix_procurement_vendor_payment_vendor", PAYMENT, ["company_id", "vendor_party_id"])
    op.create_table(
        ALLOCATION,
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("vendor_bill_id", sa.Uuid(), nullable=True),
        sa.Column("purchase_order_id", sa.Uuid(), nullable=True),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        *_tenant(ALLOCATION),
        sa.ForeignKeyConstraint(["payment_id"], [f"{PAYMENT}.id"],
                                name=op.f(f"fk_{ALLOCATION}_payment_id_{PAYMENT}"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["vendor_bill_id"], [f"{BILL}.id"],
                                name=op.f(f"fk_{ALLOCATION}_vendor_bill_id_{BILL}"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["purchase_order_id"], [f"{PO}.id"],
                                name=op.f(f"fk_{ALLOCATION}_purchase_order_id_{PO}"), ondelete="RESTRICT"),
        sa.CheckConstraint("amount > 0", name=op.f(f"ck_{ALLOCATION}_amount_positive")),
        sa.CheckConstraint("(vendor_bill_id IS NULL) <> (purchase_order_id IS NULL)", name=op.f(f"ck_{ALLOCATION}_one_target")),
    )
    op.create_index("ix_procurement_vendor_payment_allocation_bill", ALLOCATION, ["company_id", "vendor_bill_id"])
    op.create_index("ix_procurement_vendor_payment_allocation_po", ALLOCATION, ["company_id", "purchase_order_id"])
    for table in (PAYMENT, ALLOCATION):
        op.create_index(op.f(f"ix_{table}_company_id"), table, ["company_id"])
        helpers.enable_tenant_rls(table)
        helpers.grant_app(table)
        helpers.append_only(table)  # revokes UPDATE and DELETE again: recorded payments are never changed


def downgrade() -> None:
    op.drop_table(ALLOCATION)
    op.drop_table(PAYMENT)
    op.drop_index("ix_procurement_vendor_bill_payment", table_name=BILL)
    op.drop_constraint(op.f(f"ck_{BILL}_paid_within_total"), BILL, type_="check")
    op.drop_constraint(op.f(f"ck_{BILL}_payment_status_values"), BILL, type_="check")
    op.drop_column(BILL, "payment_status")
    op.drop_column(BILL, "paid_amount")
    op.drop_constraint(op.f(f"ck_{LINE}_description_length"), LINE, type_="check")
    op.drop_constraint(op.f(f"fk_{LINE}_photo_file_id_file_object"), LINE, type_="foreignkey")
    op.drop_column(LINE, "photo_file_id")
    op.drop_column(LINE, "description")
    op.drop_index("ix_procurement_purchase_order_entity", table_name=PO)
    op.drop_column(PO, "billing_entity_code")
