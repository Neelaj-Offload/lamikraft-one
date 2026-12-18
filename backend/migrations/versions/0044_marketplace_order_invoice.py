"""A marketplace order's company GST bill

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-18 00:00:00+00:00

Meeting of 2026-12-08: marketplaces bill every order themselves, but a registered (GST) buyer, about 1 in 100, needs
the company's own bill, raised in the ERP in Tally's invoice series. ``marketplaces_order.invoice_id`` is the finance
invoice raised for the order, so it is billed once (a cancelled bill frees it). No foreign key: the invoice belongs to
the finance module and is read through it.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044"
down_revision: str | Sequence[str] | None = "0043"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "marketplaces_order"


def upgrade() -> None:
    op.add_column(T, sa.Column("invoice_id", sa.Uuid(as_uuid=True), nullable=True))
    op.create_index("ix_marketplaces_order_invoice", T, ["company_id", "invoice_id"])


def downgrade() -> None:
    op.drop_index("ix_marketplaces_order_invoice", table_name=T)
    op.drop_column(T, "invoice_id")
