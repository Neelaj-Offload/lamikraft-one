"""Expenses events (events.md §3.13: ids, the claim number, the claimant, the category code and the version only),
the ``CLM-YYYY-NNNN`` sequence and the ``expenses_policy`` setting (the claim categories)."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator

from app.core.errors import ValidationFailed
from app.platform.numbering.defs import SequenceDef
from app.platform.org.settings import SettingDef

SUBMITTED = "expenses.claim.submitted"
APPROVED = "expenses.claim.approved"
REJECTED = "expenses.claim.rejected"
PAID = "expenses.claim.paid"

EMITTED_EVENTS: tuple[str, ...] = (SUBMITTED, APPROVED, REJECTED, PAID)

CLAIM_SEQUENCE = SequenceDef(
    key="expenses.claim",
    name="Expense claim number",
    format_template="CLM-{yyyy}-{seq:04}",
    reset_policy="yearly",
    resource_type="expenses.claim",
)

_CODE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")


class ExpenseCategory(BaseModel):
    code: str = Field(min_length=2, max_length=40)
    label: str = Field(min_length=1, max_length=60)

    @field_validator("code")
    @classmethod
    def _code(cls, value: str) -> str:
        if not _CODE.match(value):
            raise ValueError("a category code is lower-case letters, digits and underscores")
        return value


DEFAULT_CATEGORIES = (
    ExpenseCategory(code="travel", label="Travel"),
    ExpenseCategory(code="food", label="Food"),
    ExpenseCategory(code="courier", label="Courier"),
    ExpenseCategory(code="exhibition", label="Exhibition"),
    ExpenseCategory(code="other", label="Other"),
)


class ExpensesPolicy(BaseModel):
    """The claim categories offered to claimants (codes are kept on claims; a removed code stays readable)."""

    categories: list[ExpenseCategory] = Field(
        default_factory=lambda: [c.model_copy() for c in DEFAULT_CATEGORIES], min_length=1, max_length=30
    )


def _validate(_uow: object, value: BaseModel) -> None:
    codes = [c.code for c in value.categories]  # type: ignore[attr-defined]
    if len(codes) != len(set(codes)):
        raise ValidationFailed(code="validation_failed",
                               errors=[{"loc": ["categories"], "code": "duplicate_category_code"}])


EXPENSES_POLICY = SettingDef(
    key="expenses_policy",
    model=ExpensesPolicy,
    description="Reimbursement claim categories (travel, food, courier, exhibition, other)",
    read_permission="org.settings.read",
    manage_permission="org.settings.manage",
    validate=_validate,
    owner_module="expenses",
)
SETTINGS = [EXPENSES_POLICY]
