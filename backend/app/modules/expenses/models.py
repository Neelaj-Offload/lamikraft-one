"""``expenses_claim``: one reimbursement claim (claimant, date, category, amount, description, receipt photo) and its
decision trail (submitted, approved or rejected with a reason, paid). The claimant is ``owner_user_id`` (the scope
column of ``expenses.claim.*``)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import Base, TenantEntity, VersionMixin
from app.modules.expenses.enums import ClaimStatus

_CURRENCIES = "('INR','EUR','USD','GBP')"


def _user_fk(nullable: bool = True) -> Any:
    return mapped_column(Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="RESTRICT"), nullable=nullable)


class ExpenseClaim(TenantEntity, VersionMixin, Base):
    __tablename__ = "expenses_claim"

    claim_number: Mapped[str] = mapped_column(String(20), nullable=False)
    owner_user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="RESTRICT"), nullable=False
    )
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    #: a code from the ``expenses_policy`` setting's categories (travel, food, courier, exhibition, other, ...)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    description: Mapped[str] = mapped_column(String(500), nullable=False)
    receipt_file_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("file_object.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=ClaimStatus.DRAFT.value, info={"enum": ClaimStatus}
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_by: Mapped[uuid.UUID | None] = _user_fk()
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_by: Mapped[uuid.UUID | None] = _user_fk()
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    paid_by: Mapped[uuid.UUID | None] = _user_fk()
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: the company-local date the money went out (the P&L month of a paid claim)
    paid_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    payment_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)

    __table_args__ = (
        UniqueConstraint("company_id", "claim_number", name="uq_expenses_claim_number"),
        Index("ix_expenses_claim_owner", "company_id", "owner_user_id", "status"),
        Index("ix_expenses_claim_status", "company_id", "status", "expense_date"),
        CheckConstraint(f"currency IN {_CURRENCIES}", name="currency_enabled"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("approved_by IS NULL OR approved_by <> owner_user_id", name="claimant_never_approves"),
        CheckConstraint("status <> 'rejected' OR (rejection_reason IS NOT NULL AND rejected_at IS NOT NULL)",
                        name="rejected_has_reason"),
        CheckConstraint("status NOT IN ('approved','paid') OR approved_at IS NOT NULL", name="approved_has_approver"),
        CheckConstraint("status <> 'paid' OR (paid_at IS NOT NULL AND paid_on IS NOT NULL)", name="paid_has_date"),
    )
