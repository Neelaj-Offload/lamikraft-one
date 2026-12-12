"""Expenses API models. Amounts are ``DecimalStr`` / ``Money``; nothing is a float."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.http.capabilities import Capability, TransitionRead
from app.core.money import CurrencyCode, DecimalStr, Money
from app.modules.expenses.events import ExpenseCategory


class ExpenseUserRef(BaseModel):
    id: uuid.UUID
    display_name: str | None


class ClaimCreate(BaseModel):
    expense_date: date
    category: str = Field(min_length=2, max_length=40)
    amount: DecimalStr
    #: defaults to the company's base currency
    currency: CurrencyCode | None = None
    description: str = Field(min_length=1, max_length=500)
    #: an uploaded receipt photo or PDF (``POST /api/v1/files``)
    receipt_file_id: uuid.UUID | None = None
    #: save and submit in one step
    submit: bool = False


class ClaimUpdate(BaseModel):
    """Dirty fields of a draft plus ``expected_version``; ``receipt_file_id: null`` removes the receipt."""

    expected_version: int
    expense_date: date | None = None
    category: str | None = Field(default=None, min_length=2, max_length=40)
    amount: DecimalStr | None = None
    currency: CurrencyCode | None = None
    description: str | None = Field(default=None, min_length=1, max_length=500)
    receipt_file_id: uuid.UUID | None = None


class ClaimTransition(BaseModel):
    action: Literal["submit", "approve", "reject", "pay"]
    expected_version: int
    #: required to reject: what the claimant should know
    reason: str | None = Field(default=None, max_length=500)
    #: optional on pay: the bank or cash reference
    payment_reference: str | None = Field(default=None, max_length=120)


class ClaimReceipt(BaseModel):
    file_id: uuid.UUID
    name: str
    content_type: str
    url: str


class ClaimRead(BaseModel):
    id: uuid.UUID
    claim_number: str
    claimant: ExpenseUserRef
    expense_date: date
    category: str
    category_label: str
    amount: Money
    description: str
    receipt: ClaimReceipt | None
    status: str
    submitted_at: datetime | None
    approved_by: ExpenseUserRef | None
    approved_at: datetime | None
    rejected_by: ExpenseUserRef | None
    rejected_at: datetime | None
    rejection_reason: str | None
    paid_by: ExpenseUserRef | None
    paid_at: datetime | None
    paid_on: date | None
    payment_reference: str | None
    created_at: datetime
    version: int
    capabilities: dict[str, Capability]
    allowed_transitions: list[TransitionRead]


class ClaimOptions(BaseModel):
    """What a claimant may choose: the categories (``expenses_policy``) and the currencies, base currency first."""

    categories: list[ExpenseCategory]
    default_currency: CurrencyCode
    currencies: list[CurrencyCode]


class CategoryTotal(BaseModel):
    category: str
    label: str
    amount: DecimalStr


class PaidClaimTotals(BaseModel):
    """Paid reimbursements in one currency, by month (``YYYY-MM``) and category (for the P&L)."""

    currency: CurrencyCode
    months: dict[str, list[CategoryTotal]]
    #: paid claims in the period in other currencies (never converted)
    other_currencies: dict[str, int]
