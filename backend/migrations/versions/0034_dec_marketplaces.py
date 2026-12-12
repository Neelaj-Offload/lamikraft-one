"""December scope L2: marketplace low-stock rules, online stock and settlement reports

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-12 00:00:00+00:00

- ``marketplaces_channel.flag_below`` (default 10) and ``pause_below`` (default 5); ``marketplaces_listing.stock_state``
  (ok / low_stock / paused_low_stock, set on every push).
- ``inventory_location.stock_category`` gains ``online``; every warehouse gains an ``ONLINE`` location (internal,
  stock-bearing, not available to regular sales or reservations): cartons blocked for the marketplaces.
- ``marketplaces_settlement`` and ``marketplaces_settlement_line``: uploaded settlement reports (Amazon flat file v2,
  Flipkart settlement report, the generic template), one line per amount with its heading as written. Tenant tables
  with forced RLS.

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L2)
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations import helpers

revision: str = "0034"
down_revision: str | Sequence[str] | None = "0033"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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
    # ---- low-stock rules ------------------------------------------------------------------------------------------
    op.add_column("marketplaces_channel", sa.Column("flag_below", sa.Numeric(18, 6), nullable=False, server_default="10"))
    op.add_column("marketplaces_channel", sa.Column("pause_below", sa.Numeric(18, 6), nullable=False, server_default="5"))
    op.create_check_constraint("stock_thresholds", "marketplaces_channel", "pause_below >= 0 AND flag_below >= pause_below")
    op.add_column("marketplaces_listing", sa.Column("stock_state", sa.String(20), nullable=True))
    op.create_check_constraint("stock_state_values", "marketplaces_listing",
                               "stock_state IS NULL OR stock_state IN ('ok','low_stock','paused_low_stock')")

    # ---- online stock -----------------------------------------------------------------------------------------------
    op.drop_constraint(op.f("ck_inventory_location_stock_category_values"), "inventory_location", type_="check")
    op.create_check_constraint(
        "stock_category_values", "inventory_location",
        "stock_category IS NULL OR stock_category IN ('inventory', 'sample', 'exhibition', 'online')",
    )
    # RLS is forced: each company's rows are written under its own app.company_id
    op.execute(
        """
        DO $$
        DECLARE c record;
        BEGIN
            FOR c IN SELECT id FROM company LOOP
                PERFORM set_config('app.company_id', c.id::text, true);
                INSERT INTO inventory_location
                    (id, company_id, warehouse_id, code, name, location_type, is_stock_bearing, counts_available,
                     is_default, is_active, stock_category, created_at, updated_at)
                SELECT gen_random_uuid(), c.id, w.id, 'ONLINE', 'Online stock', 'internal', true, false, false, true,
                       'online', now(), now()
                  FROM inventory_warehouse w
                 WHERE w.company_id = c.id
                ON CONFLICT DO NOTHING;
            END LOOP;
            PERFORM set_config('app.company_id', '', true);
        END $$;
        """
    )

    # ---- settlement reports -----------------------------------------------------------------------------------------
    op.create_table(
        "marketplaces_settlement",
        sa.Column("channel_id", sa.Uuid(), nullable=False),
        sa.Column("parser", sa.String(20), nullable=False),
        sa.Column("external_ref", sa.String(80), nullable=True),
        sa.Column("period_from", sa.Date(), nullable=True),
        sa.Column("period_to", sa.Date(), nullable=True),
        sa.Column("source_file_id", sa.Uuid(), nullable=False),
        sa.Column("source_file_name", sa.String(255), nullable=False),
        sa.Column("source_sha256", sa.CHAR(64), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("gross_amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("deductions_amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("other_amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("net_amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("unmapped_count", sa.Integer(), nullable=False),
        *_tenant("marketplaces_settlement"),
        sa.ForeignKeyConstraint(["channel_id"], ["marketplaces_channel.id"],
                                name=op.f("fk_marketplaces_settlement_channel_id_marketplaces_channel"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["source_file_id"], ["file_object.id"],
                                name=op.f("fk_marketplaces_settlement_source_file_id_file_object"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["uploaded_by"], ["app_user.id"],
                                name=op.f("fk_marketplaces_settlement_uploaded_by_app_user"), ondelete="RESTRICT"),
        sa.UniqueConstraint("company_id", "channel_id", "source_sha256", name="uq_marketplaces_settlement_file"),
        sa.CheckConstraint("parser IN ('amazon','flipkart','generic')", name=op.f("ck_marketplaces_settlement_parser_values")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_marketplaces_settlement_currency_format")),
        sa.CheckConstraint("period_from IS NULL OR period_to IS NULL OR period_from <= period_to",
                           name=op.f("ck_marketplaces_settlement_period_order")),
    )
    op.create_index("ix_marketplaces_settlement_channel", "marketplaces_settlement", ["company_id", "channel_id", "created_at"])
    op.create_table(
        "marketplaces_settlement_line",
        sa.Column("settlement_id", sa.Uuid(), nullable=False),
        sa.Column("row_no", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.String(80), nullable=True),
        sa.Column("channel_sku", sa.String(80), nullable=True),
        sa.Column("product_id", sa.Uuid(), nullable=True),
        sa.Column("heading", sa.String(120), nullable=False),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=True),
        sa.Column("posted_on", sa.Date(), nullable=True),
        *_tenant("marketplaces_settlement_line"),
        sa.ForeignKeyConstraint(["settlement_id"], ["marketplaces_settlement.id"],
                                name=op.f("fk_marketplaces_settlement_line_settlement_id_marketplaces_settlement"),
                                ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["catalogue_product.id"],
                                name=op.f("fk_marketplaces_settlement_line_product_id_catalogue_product"), ondelete="RESTRICT"),
        sa.CheckConstraint("kind IN ('sale','deduction','other')", name=op.f("ck_marketplaces_settlement_line_kind_values")),
    )
    op.create_index("ix_marketplaces_settlement_line_settlement", "marketplaces_settlement_line", ["company_id", "settlement_id"])
    for table in ("marketplaces_settlement", "marketplaces_settlement_line"):
        op.create_index(op.f(f"ix_{table}_company_id"), table, ["company_id"])
        helpers.enable_tenant_rls(table)
        helpers.grant_app(table)


def downgrade() -> None:
    for table in ("marketplaces_settlement_line", "marketplaces_settlement"):
        op.drop_table(table)
    # RLS is forced, so the ONLINE locations are removed company by company, as the upgrade added them. A location
    # that still holds stock (or is referenced by the ledger) stops the downgrade instead of being dropped silently.
    op.execute(
        """
        DO $$
        DECLARE c record; left_over integer := 0;
        BEGIN
            FOR c IN SELECT id FROM company LOOP
                PERFORM set_config('app.company_id', c.id::text, true);
                DELETE FROM inventory_location l
                 WHERE l.company_id = c.id AND l.stock_category = 'online'
                   AND NOT EXISTS (SELECT 1 FROM inventory_stock_balance b WHERE b.location_id = l.id);
                left_over := left_over + (SELECT count(*) FROM inventory_location l
                                           WHERE l.company_id = c.id AND l.stock_category = 'online');
            END LOOP;
            PERFORM set_config('app.company_id', '', true);
            IF left_over > 0 THEN
                RAISE EXCEPTION 'Cannot downgrade 0034: % online stock location(s) still hold stock; move it first',
                    left_over;
            END IF;
        END $$;
        """
    )
    op.drop_constraint(op.f("ck_inventory_location_stock_category_values"), "inventory_location", type_="check")
    op.create_check_constraint(
        "stock_category_values", "inventory_location",
        "stock_category IS NULL OR stock_category IN ('inventory', 'sample', 'exhibition')",
    )
    op.drop_constraint(op.f("ck_marketplaces_listing_stock_state_values"), "marketplaces_listing", type_="check")
    op.drop_column("marketplaces_listing", "stock_state")
    op.drop_constraint(op.f("ck_marketplaces_channel_stock_thresholds"), "marketplaces_channel", type_="check")
    op.drop_column("marketplaces_channel", "pause_below")
    op.drop_column("marketplaces_channel", "flag_below")
