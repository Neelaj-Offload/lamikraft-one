"""Tally sales-voucher CSV (December scope L5): one row per line of every invoice issued in a date range, in a layout
the accounts team imports into Tally. The column layout is documented in ``docs/runbooks/tally-export.md`` and is
**to be confirmed by the accounts team**; credit notes are not exported (Phase 1 decision of 2026-12-12).

- Party name, GSTIN and state come from the billing snapshot frozen at issue; the state is the place of supply (the
  customer's GST state) or ``Export`` (customer outside India).
- CGST / SGST / IGST are the split stored at issue (invoices issued before the split existed get it computed with
  today's company data, the same rule).
- ``registered_only`` keeps invoices whose customer had a GSTIN on the invoice (B2B).
- The ledger is the configured sales account (``finance_account_mapping.sales_account``); blank when not set.
- Every cell goes through ``core/csv_safe`` (formula-inert, UTF-8 with BOM, CRLF), like every CSV in the app.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.core.csv_safe import write_csv
from app.core.errors import ValidationFailed
from app.modules.finance import common as c
from app.modules.finance import gst, gst_invoice
from app.modules.finance.enums import DocType
from app.modules.finance.models import Invoice
from app.platform.uow import UnitOfWork

HEADERS = (
    "Date",
    "Voucher type",
    "Voucher number",
    "Party name",
    "GSTIN",
    "State",
    "Ledger",
    "Item",
    "HSN",
    "Quantity",
    "Unit",
    "Rate",
    "Taxable value",
    "CGST",
    "SGST",
    "IGST",
    "Total",
    "Currency",
)
VOUCHER_TYPE = "Sales"
EXPORT_STATE = "Export"
MAX_DAYS = 366


@dataclass(frozen=True)
class VoucherLine:
    """One invoice line with everything a row needs (built from the database; pure from here on)."""

    document_date: date
    document_number: str
    party_name: str
    gstin: str | None
    treatment: str
    place_of_supply_code: str | None
    ledger: str | None
    item_code: str | None
    description: str
    hsn: str | None
    quantity: Decimal
    unit: str
    rate: Decimal
    taxable_value: Decimal
    cgst: Decimal | None
    sgst: Decimal | None
    igst: Decimal | None
    currency: str


def state_cell(line: VoucherLine) -> str:
    if line.treatment == gst.GstTreatment.EXPORT.value:
        return EXPORT_STATE
    return gst.state_name(line.place_of_supply_code) or ""


def row(line: VoucherLine) -> list[object]:
    """One CSV row. Amounts stay Decimal (numeric cells); text is escaped by ``write_csv``."""
    tax = sum((x for x in (line.cgst, line.sgst, line.igst) if x is not None), Decimal(0))
    item = f"{line.item_code} · {line.description}" if line.item_code else line.description
    return [
        line.document_date,
        VOUCHER_TYPE,
        line.document_number,
        line.party_name,
        line.gstin or "",
        state_cell(line),
        line.ledger or "",
        item,
        line.hsn or "",
        line.quantity.normalize(),
        line.unit,
        line.rate,
        line.taxable_value,
        line.cgst if line.cgst is not None else Decimal(0),
        line.sgst if line.sgst is not None else Decimal(0),
        line.igst if line.igst is not None else Decimal(0),
        line.taxable_value + tax,
        line.currency,
    ]


def to_csv(lines: Iterable[VoucherLine]) -> bytes:
    return write_csv(HEADERS, (row(ln) for ln in lines))


def _ledger(uow: UnitOfWork) -> str | None:
    from app.platform.org.service import stored_or_default

    return stored_or_default(uow, "finance_account_mapping").model_dump(mode="json").get("sales_account") or None


def voucher_lines(uow: UnitOfWork, date_from: date, date_to: date, *, registered_only: bool = False) -> list[VoucherLine]:
    """Issued invoices (not credit notes) dated ``date_from``..``date_to`` inclusive, one entry per line, ordered by
    date, number and line."""
    uow.actor.require(c.EXPORT_RUN)
    if date_to < date_from:
        raise ValidationFailed(code="validation_failed", errors=[{"loc": ["query", "to"], "code": "before_from"}])
    if (date_to - date_from).days >= MAX_DAYS:
        raise ValidationFailed(code="validation_failed", errors=[{"loc": ["query", "to"], "code": "range_too_long"}])
    invoices = list(uow.session.scalars(
        select(Invoice).where(
            Invoice.company_id == uow.actor.company_id,
            Invoice.doc_type == DocType.INVOICE.value,
            Invoice.status == c.ISSUED,
            Invoice.document_date >= date_from,
            Invoice.document_date <= date_to,
        ).order_by(Invoice.document_date, Invoice.document_number)
    ))
    ledger = _ledger(uow)
    out: list[VoucherLine] = []
    for inv in invoices:
        snapshot = inv.billing_snapshot or {}
        gstin = gst_invoice.customer_gstin(snapshot)
        if registered_only and not gstin:
            continue
        lines = c.lines_of(uow, inv)
        splits = gst_invoice.line_splits(uow, inv, lines)
        treatment = inv.gst_treatment
        pos_code = inv.place_of_supply_code
        if treatment is None:
            decided = gst_invoice.decide(uow, inv, snapshot)
            treatment, pos_code = decided.treatment.value, decided.place_of_supply
        party = str(snapshot.get("legal_name") or inv.party_name)
        for ln in lines:
            split = splits.get(ln.id)
            out.append(VoucherLine(
                document_date=inv.document_date, document_number=inv.document_number or "", party_name=party,  # type: ignore[arg-type]
                gstin=gstin, treatment=treatment, place_of_supply_code=pos_code, ledger=ledger,
                item_code=ln.item_code, description=ln.description, hsn=ln.hsn_sac, quantity=Decimal(ln.quantity),
                unit=ln.uom_code, rate=Decimal(ln.unit_price), taxable_value=Decimal(ln.amount),
                cgst=split.cgst if split else None, sgst=split.sgst if split else None,
                igst=split.igst if split else None, currency=inv.currency,
            ))
    return out


def export(uow: UnitOfWork, date_from: date, date_to: date, *, registered_only: bool = False) -> tuple[str, bytes]:
    lines = voucher_lines(uow, date_from, date_to, registered_only=registered_only)
    uow.audit("finance.tally.exported", resource_type="finance.invoice",
              resource_label=f"{date_from.isoformat()}..{date_to.isoformat()}" + (" registered" if registered_only else ""))
    suffix = "-registered" if registered_only else ""
    return f"tally-sales-{date_from.isoformat()}-to-{date_to.isoformat()}{suffix}.csv", to_csv(lines)
