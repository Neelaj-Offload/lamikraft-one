"""December 2026, lane L6: reimbursement claims

Revision ID: 0038
Revises: 0037
Create Date: 2026-12-12 00:00:00+00:00

``expenses_claim``: one reimbursement claim (claimant, date, category, amount and currency, description, receipt file)
with its decision trail (submitted, approved or rejected with a reason, paid). Tenant table with forced RLS; the
claimant never approves their own claim (CHECK). Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L6).
The integrator re-chains this revision after the other December lanes (0033-0037).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from migrations import helpers

revision: str = "0038"
down_revision: str | Sequence[str] | None = "0037"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "expenses_claim"
STATUSES = ("draft", "submitted", "approved", "rejected", "paid")


def _user(column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["app_user.id"], name=op.f(f"fk_{TABLE}_{column}_app_user"), ondelete="RESTRICT")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("company_id", sa.Uuid(), nullable=False),
        sa.Column("claim_number", sa.String(20), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("category", sa.String(40), nullable=False),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("description", sa.String(500), nullable=False),
        sa.Column("receipt_file_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_by", sa.Uuid(), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejection_reason", sa.String(500), nullable=True),
        sa.Column("paid_by", sa.Uuid(), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_on", sa.Date(), nullable=True),
        sa.Column("payment_reference", sa.String(120), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["company.id"], name=op.f(f"fk_{TABLE}_company_id_company"), ondelete="RESTRICT"),
        _user("owner_user_id"),
        _user("approved_by"),
        _user("rejected_by"),
        _user("paid_by"),
        _user("created_by"),
        _user("updated_by"),
        sa.ForeignKeyConstraint(["receipt_file_id"], ["file_object.id"],
                                name=op.f(f"fk_{TABLE}_receipt_file_id_file_object"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{TABLE}")),
        sa.UniqueConstraint("company_id", "claim_number", name="uq_expenses_claim_number"),
        sa.CheckConstraint("currency IN ('INR','EUR','USD','GBP')", name=op.f(f"ck_{TABLE}_currency_enabled")),
        sa.CheckConstraint("amount > 0", name=op.f(f"ck_{TABLE}_amount_positive")),
        sa.CheckConstraint("approved_by IS NULL OR approved_by <> owner_user_id", name=op.f(f"ck_{TABLE}_claimant_never_approves")),
        sa.CheckConstraint("status <> 'rejected' OR (rejection_reason IS NOT NULL AND rejected_at IS NOT NULL)",
                           name=op.f(f"ck_{TABLE}_rejected_has_reason")),
        sa.CheckConstraint("status NOT IN ('approved','paid') OR approved_at IS NOT NULL",
                           name=op.f(f"ck_{TABLE}_approved_has_approver")),
        sa.CheckConstraint("status <> 'paid' OR (paid_at IS NOT NULL AND paid_on IS NOT NULL)",
                           name=op.f(f"ck_{TABLE}_paid_has_date")),
    )
    helpers.enum_check(TABLE, "status", STATUSES)
    op.create_index("ix_expenses_claim_owner", TABLE, ["company_id", "owner_user_id", "status"])
    op.create_index("ix_expenses_claim_status", TABLE, ["company_id", "status", "expense_date"])
    op.create_index(op.f(f"ix_{TABLE}_company_id"), TABLE, ["company_id"])
    helpers.enable_tenant_rls(TABLE)
    helpers.grant_app(TABLE)


def downgrade() -> None:
    op.drop_table(TABLE)
