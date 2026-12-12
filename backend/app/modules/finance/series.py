"""The invoice number series and the GST state rule as one company setting (``finance_invoicing``), so issued invoice
numbers can follow the series the accounts team keeps in Tally.

- ``invoice_number_pattern`` (default ``INV-{fy}-{seq:04}``): literal letters, digits and ``/ - _ .`` plus the tokens
  ``{fy}`` (2026-27), ``{fy_short}`` (26-27), ``{yyyy}``, ``{yy}`` and exactly one ``{seq}`` / ``{seq:0N}`` (N digits,
  zero-padded). A series that restarts every financial year must carry ``{fy}`` or ``{fy_short}`` so numbers stay
  unique across years. The rendered number fits the 30-character invoice-number column.
- ``invoice_number_reset``: ``financial_year`` (April, the default) or ``never``.
- ``missing_state_treatment``: what an Indian customer's invoice uses when its state (or the company's) is unknown:
  ``intra_state`` (CGST + SGST, the default) or ``inter_state`` (IGST). The invoice is flagged either way.

The setting owns the ``finance.invoice`` document sequence's format: saving it re-points the sequence (numbers already
issued keep theirs and are never reused) and each issue re-checks it. Aligning with Tally's running count is a separate,
explicit step (``next_number`` on ``PUT /finance/invoice-series``): the counter of the current period only ever moves
forward.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select

from app.core.http.capabilities import Capability
from app.modules.finance import common as c
from app.modules.finance.schemas import InvoiceSeriesRead, InvoiceSeriesUpdate
from app.platform.org.settings import SettingDef
from app.platform.uow import UnitOfWork

KEY = "finance_invoicing"
SEQUENCE = "finance.invoice"
DEFAULT_PATTERN = "INV-{fy}-{seq:04}"
MAX_NUMBER_LENGTH = 30
_PIECE = re.compile(r"\{(fy|fy_short|yyyy|yy|seq(?::0[1-9])?)\}|[A-Za-z0-9/\-_.]+")
_SAMPLE = {"fy": "2026-27", "fy_short": "26-27", "yyyy": "2026", "yy": "26"}


def pattern_problems(pattern: str, reset: str) -> list[str]:
    """Why a pattern cannot be used (empty when it can)."""
    problems: list[str] = []
    pos, seqs, width, rendered = 0, 0, 0, []
    while pos < len(pattern):
        match = _PIECE.match(pattern, pos)
        if match is None:
            return [f"unsupported character or token at position {pos + 1}"]
        token = match.group(1)
        if token is None:
            rendered.append(match.group(0))
        elif token.startswith("seq"):
            seqs += 1
            width = int(token.split(":0")[1]) if ":" in token else 4
            # a busy year still fits: at least six digits of room
            rendered.append("9" * max(width, 6))
        else:
            rendered.append(_SAMPLE[token])
        pos = match.end()
    if seqs != 1:
        problems.append("the pattern needs exactly one {seq} or {seq:0N}")
    if reset == "financial_year" and "{fy}" not in pattern and "{fy_short}" not in pattern:
        problems.append("a series that restarts every financial year needs {fy} or {fy_short}")
    if reset == "never" and ("{fy}" in pattern or "{fy_short}" in pattern):
        problems.append("a series that never restarts cannot show the financial year; use {yyyy} or {yy}")
    if len("".join(rendered)) > MAX_NUMBER_LENGTH:
        problems.append(f"a number from this pattern can be longer than {MAX_NUMBER_LENGTH} characters")
    return problems


class InvoicingSettings(BaseModel):
    """Invoice numbering and the GST rule for missing states (finance; Demo defaults until the owner confirms)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    invoice_number_pattern: str = Field(default=DEFAULT_PATTERN, min_length=5, max_length=60)
    invoice_number_reset: Literal["financial_year", "never"] = "financial_year"
    missing_state_treatment: Literal["intra_state", "inter_state"] = "intra_state"

    @field_validator("invoice_number_pattern")
    @classmethod
    def _plain(cls, value: str) -> str:
        if any(ch.isspace() for ch in value):
            raise ValueError("the pattern cannot contain spaces")
        return value

    @model_validator(mode="after")
    def _usable(self) -> InvoicingSettings:
        problems = pattern_problems(self.invoice_number_pattern, self.invoice_number_reset)
        if problems:
            raise ValueError("; ".join(problems))
        return self


def _validate(uow: UnitOfWork, value: BaseModel) -> None:
    assert isinstance(value, InvoicingSettings)
    apply(uow, value)


INVOICING = SettingDef(
    key=KEY,
    model=InvoicingSettings,
    description="Invoice number series (pattern and yearly reset) and the GST treatment when a state is unknown",
    read_permission="org.settings.read",
    manage_permission=c.CONFIG_MANAGE,
    validate=_validate,
    owner_module="finance",
)


def current(uow: UnitOfWork) -> InvoicingSettings:
    from app.platform.org.service import stored_or_default

    value = stored_or_default(uow, KEY)
    assert isinstance(value, InvoicingSettings)
    return value


def apply(uow: UnitOfWork, value: InvoicingSettings | None = None) -> None:
    """Point the ``finance.invoice`` sequence at the configured pattern and reset (no-op when already there)."""
    from app.platform.numbering.service import configure

    value = value or current(uow)
    configure(uow, SEQUENCE, format_template=value.invoice_number_pattern, reset_policy=value.invoice_number_reset)


def read(uow: UnitOfWork) -> InvoiceSeriesRead:
    from app.platform.numbering.service import next_value, preview
    from app.platform.org.models import Setting

    uow.actor.require(c.INVOICE_READ)
    value = current(uow)
    apply(uow, value)
    day = c.today(uow)
    period, nxt = next_value(uow, SEQUENCE, document_date=day)
    version = uow.session.scalar(select(Setting.version).where(
        Setting.company_id == uow.actor.company_id, Setting.key == KEY, Setting.branch_id.is_(None)))
    manage = uow.actor.can(c.CONFIG_MANAGE)
    return InvoiceSeriesRead(
        invoice_number_pattern=value.invoice_number_pattern,
        invoice_number_reset=value.invoice_number_reset,
        missing_state_treatment=value.missing_state_treatment,
        default_pattern=DEFAULT_PATTERN,
        period=period,
        next_number=nxt,
        next_document_number=preview(uow, SEQUENCE, document_date=day, tokens={}),
        version=int(version or 0),
        capabilities={"manage": Capability(allowed=manage, reason_code=None if manage else "permission_denied")},
    )


def update(uow: UnitOfWork, data: InvoiceSeriesUpdate) -> InvoiceSeriesRead:
    """Save the setting (recent sign-in; version-checked) and, when asked, move the current period's counter forward
    so the next invoice number is at least ``next_number``."""
    from app.platform.numbering.service import advance_to
    from app.platform.org.service import update_setting

    uow.actor.require(c.CONFIG_MANAGE)
    update_setting(
        uow, KEY, expected_version=data.expected_version,
        value={
            "invoice_number_pattern": data.invoice_number_pattern,
            "invoice_number_reset": data.invoice_number_reset,
            "missing_state_treatment": data.missing_state_treatment,
        },
    )
    apply(uow)
    if data.next_number is not None:
        day = c.today(uow)
        advance_to(uow, SEQUENCE, document_date=day, next_number=data.next_number)
        uow.audit("finance.invoice_series.aligned", resource_type="org.setting", resource_label=KEY)
    return read(uow)
