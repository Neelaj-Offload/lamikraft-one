"""December scope L1: domestic/export market on parties, samples "in making"

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-12 00:00:00+00:00

``parties_party.market`` (``domestic``, ``export``, NULL = not set) with an index for the list filter; existing
parties with the customer role are backfilled from their country (IN -> domestic, any other -> export, none -> NULL,
as `lk import leads` derives it).
``sales_sample`` gains the status ``in_making`` (between ``requested`` and ``dispatched``) and
``making_started_at``; the "dispatched recorded" check treats ``in_making`` like ``requested``.
Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L1)
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations import helpers

revision: str = "0033"
down_revision: str | Sequence[str] | None = "0032"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MARKETS = ("domestic", "export")
SAMPLE_STATUSES = ("requested", "in_making", "dispatched", "delivered", "feedback_received", "closed", "cancelled")
SAMPLE_STATUSES_0032 = ("requested", "dispatched", "delivered", "feedback_received", "closed", "cancelled")


def upgrade() -> None:
    # ---- parties: domestic / export market --------------------------------------------------------------------
    op.add_column("parties_party", sa.Column("market", sa.String(length=10), nullable=True))
    op.create_check_constraint(
        "market_values", "parties_party", "market IS NULL OR market IN ('domestic', 'export')"
    )
    op.create_index("ix_parties_party_market", "parties_party", ["company_id", "market"])
    # RLS is forced: write each company's rows under its own app.company_id
    op.execute(
        """
        DO $$
        DECLARE c record;
        BEGIN
            FOR c IN SELECT id FROM company LOOP
                PERFORM set_config('app.company_id', c.id::text, true);
                UPDATE parties_party
                   SET market = CASE WHEN country_code = 'IN' THEN 'domestic' ELSE 'export' END
                 WHERE company_id = c.id AND market IS NULL AND country_code IS NOT NULL
                   AND 'customer' = ANY(roles);
            END LOOP;
            PERFORM set_config('app.company_id', '', true);
        END $$;
        """
    )

    # ---- samples: in making --------------------------------------------------------------------------------------
    op.add_column("sales_sample", sa.Column("making_started_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(op.f("ck_sales_sample_status_values"), "sales_sample", type_="check")
    helpers.enum_check("sales_sample", "status", SAMPLE_STATUSES)
    op.drop_constraint(op.f("ck_sales_sample_dispatched_recorded"), "sales_sample", type_="check")
    op.create_check_constraint(
        "dispatched_recorded",
        "sales_sample",
        "(status IN ('requested', 'in_making', 'cancelled')) OR dispatched_at IS NOT NULL",
    )


def downgrade() -> None:
    op.execute("UPDATE sales_sample SET status = 'requested' WHERE status = 'in_making'")
    op.drop_constraint(op.f("ck_sales_sample_dispatched_recorded"), "sales_sample", type_="check")
    op.create_check_constraint(
        "dispatched_recorded", "sales_sample", "(status IN ('requested', 'cancelled')) OR dispatched_at IS NOT NULL"
    )
    op.drop_constraint(op.f("ck_sales_sample_status_values"), "sales_sample", type_="check")
    helpers.enum_check("sales_sample", "status", SAMPLE_STATUSES_0032)
    op.drop_column("sales_sample", "making_started_at")
    op.drop_index("ix_parties_party_market", table_name="parties_party")
    op.drop_constraint(op.f("ck_parties_party_market_values"), "parties_party", type_="check")
    op.drop_column("parties_party", "market")
