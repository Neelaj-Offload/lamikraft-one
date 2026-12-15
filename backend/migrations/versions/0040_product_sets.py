"""Marketplace catalogue: sets built from their parts

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-14 00:00:00+00:00

- ``catalogue_product.item_class`` gains ``set``: a set is never stock-tracked; its stock is what its parts allow.
- ``catalogue_product_component``: one row per (set, part) with the quantity of the part in one set (> 0). A part is
  never the set itself; that a part is never itself a set (one level only) is checked by the catalogue service.
  Both product references cascade, so a hard delete (import rollback, demo reset) takes the rows with it.

Spec: docs/superpowers/specs/2026-12-14-marketplace-catalogue-go-live-design.md (1. Sets in the catalogue)
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations import helpers

revision: str = "0040"
down_revision: str | Sequence[str] | None = "0039"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

P = "catalogue_product"
T = "catalogue_product_component"


def upgrade() -> None:
    op.drop_constraint(op.f(f"ck_{P}_item_class_values"), P, type_="check")
    op.create_check_constraint("item_class_values", P, "item_class IN ('finished', 'raw_material', 'packaging', 'set')")

    op.create_table(
        T,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("set_product_id", sa.Uuid(), nullable=False),
        sa.Column("component_product_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Numeric(18, 6), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_id"], ["company.id"], name=op.f(f"fk_{T}_company_id_company"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["set_product_id"], [f"{P}.id"], name=op.f(f"fk_{T}_set_product_id_{P}"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["component_product_id"], [f"{P}.id"], name=op.f(f"fk_{T}_component_product_id_{P}"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{T}")),
        sa.UniqueConstraint("company_id", "set_product_id", "component_product_id", name="uq_catalogue_product_component"),
        sa.CheckConstraint("quantity > 0", name=op.f(f"ck_{T}_quantity_positive")),
        sa.CheckConstraint("set_product_id <> component_product_id", name=op.f(f"ck_{T}_not_itself")),
    )
    op.create_index(op.f(f"ix_{T}_company_id"), T, ["company_id"])
    op.create_index("ix_catalogue_product_component_component", T, ["company_id", "component_product_id"])
    helpers.enable_tenant_rls(T)
    helpers.grant_app(T)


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
                UPDATE {P} SET item_class = 'finished' WHERE company_id = c.id AND item_class = 'set';
            END LOOP;
            PERFORM set_config('app.company_id', '', true);
        END $$;
        """
    )
    op.drop_constraint(op.f(f"ck_{P}_item_class_values"), P, type_="check")
    op.create_check_constraint("item_class_values", P, "item_class IN ('finished', 'raw_material', 'packaging')")
