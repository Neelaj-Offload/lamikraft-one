"""Challans issued from a billing entity (Crown or Panel Art)

Revision ID: 0043
Revises: 0042
Create Date: 2026-12-18 00:00:00+00:00

Meeting of 2026-12-08: a delivery challan "Crown se bhi aayega, different type ka format": Crown (export) and Panel Art
(domestic) each issue their own challans. ``challans_challan.billing_entity_code`` names the ``billing_entities``
company setting's entity the challan is issued from, as purchase orders already do; the printed FROM block then shows
that entity's legal name, address and GSTIN. NULL (every existing challan, and companies without entities) keeps
printing the company identity.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043"
down_revision: str | Sequence[str] | None = "0042"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

T = "challans_challan"


def upgrade() -> None:
    op.add_column(T, sa.Column("billing_entity_code", sa.String(20), nullable=True))
    op.create_index("ix_challans_challan_entity", T, ["company_id", "billing_entity_code"])


def downgrade() -> None:
    op.drop_index("ix_challans_challan_entity", table_name=T)
    op.drop_column(T, "billing_entity_code")
