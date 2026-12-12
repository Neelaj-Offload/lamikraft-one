"""Profit and loss by month (``GET /finance/pnl``, ``finance.report.read``), in one currency.

Rows, each with one column per month and a total:

- **sales**: issued invoices net of tax (``subtotal_amount``, by ``document_date``), less issued credit notes (net of
  tax, by their own date): ``invoiced``, ``credit_notes`` and ``net_sales``;
- **cost of goods**: the cost of record (``pricing_product_cost``, the latest version effective on the invoice date)
  times the invoiced quantity, only where the cost is in the report currency and the invoice line's unit. Lines
  without such a cost are counted and listed (``uncosted_lines``), never guessed. Credit notes do not reverse cost;
- **gross margin** = net sales − cost of goods;
- **vendor bills** by vendor (procurement has no bill categories; the procurement reader ``vendor_bill_totals``);
- **paid reimbursements** by category (the expenses reader ``paid_totals``, by the date paid);
- **net** = gross margin − vendor bills − paid reimbursements.

Amounts are never summed across currencies and nothing is converted: documents in other currencies are counted in
``other_currencies`` (the screen offers to switch). Cost, gross margin and net are restricted (``pricing.cost.read``,
the same guard as quote margins) and redacted for anyone without it.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.errors import ValidationFailed
from app.core.money import CURRENCY_EXPONENT, CurrencyCode, DecimalStr, quantize_money
from app.modules.finance import common as c
from app.modules.finance.enums import DocType, InvoiceStatus
from app.modules.finance.models import Invoice, InvoiceLine
from app.modules.finance.schemas import COST_GUARD
from app.platform.authz.redaction import redact
from app.platform.uow import UnitOfWork

REPORT_READ = "finance.report.read"
MAX_MONTHS = 24
UNCOSTED_LIMIT = 100


class PnlRow(BaseModel):
    key: str
    label: str
    #: one amount per month of ``PnlReport.months``, in the same order
    amounts: list[DecimalStr]
    total: DecimalStr


class UncostedLine(BaseModel):
    invoice_id: uuid.UUID
    document_number: str | None
    line_no: int
    description: str
    #: no_product, missing, currency_mismatch, unit_mismatch
    reason: str


class OtherCurrency(BaseModel):
    currency: CurrencyCode
    invoices: int = 0
    credit_notes: int = 0
    vendor_bills: int = 0
    reimbursements: int = 0


class PnlReport(BaseModel):
    currency: CurrencyCode
    date_from: date
    date_to: date
    #: ``YYYY-MM`` column keys
    months: list[str]
    invoiced: PnlRow
    credit_notes: PnlRow
    net_sales: PnlRow
    cost_of_goods: Annotated[PnlRow | None, COST_GUARD] = None
    gross_margin: Annotated[PnlRow | None, COST_GUARD] = None
    vendor_bills: list[PnlRow]
    vendor_bills_total: PnlRow
    reimbursements: list[PnlRow]
    reimbursements_total: PnlRow
    net: Annotated[PnlRow | None, COST_GUARD] = None
    #: invoiced lines in the period whose cost of goods is unknown (excluded from cost of goods)
    lines_without_cost: int
    uncosted_lines: list[UncostedLine]
    other_currencies: list[OtherCurrency]
    redacted_fields: list[str] = Field(default_factory=list)


# ---- helpers ---------------------------------------------------------------------------------------------------------
def month_keys(date_from: date, date_to: date) -> list[str]:
    out, y, m = [], date_from.year, date_from.month
    while (y, m) <= (date_to.year, date_to.month):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _month(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _row(key: str, label: str, months: list[str], cells: dict[str, Decimal], currency: str) -> PnlRow:
    amounts = [quantize_money(cells.get(m, c.ZERO), currency) for m in months]
    return PnlRow(key=key, label=label, amounts=amounts, total=quantize_money(sum(amounts, c.ZERO), currency))


def _combine(key: str, label: str, months: list[str], currency: str, plus: list[PnlRow], minus: list[PnlRow]) -> PnlRow:
    cells: dict[str, Decimal] = {}
    for i, m in enumerate(months):
        cells[m] = sum((Decimal(r.amounts[i]) for r in plus), c.ZERO) - sum((Decimal(r.amounts[i]) for r in minus), c.ZERO)
    return _row(key, label, months, cells, currency)


def _sum_rows(key: str, label: str, months: list[str], currency: str, rows: list[PnlRow]) -> PnlRow:
    return _combine(key, label, months, currency, rows, [])


def _default_range(uow: UnitOfWork) -> tuple[date, date]:
    today = c.today(uow)
    y, m = today.year, today.month - 5
    while m < 1:
        y, m = y - 1, m + 12
    return date(y, m, 1), today


def _documents(uow: UnitOfWork, doc_type: str, date_from: date, date_to: date) -> list[Invoice]:
    return list(uow.session.scalars(
        select(Invoice).where(
            Invoice.company_id == uow.actor.company_id, Invoice.doc_type == doc_type,
            Invoice.status == InvoiceStatus.ISSUED.value, Invoice.document_date >= date_from,
            Invoice.document_date <= date_to,
        ).order_by(Invoice.document_date, Invoice.document_number)
    ))


def _cost_of_goods(
    uow: UnitOfWork, invoices: list[Invoice], currency: str
) -> tuple[dict[str, Decimal], int, list[UncostedLine]]:
    from app.modules.finance.margin import _costs

    by_id = {inv.id: inv for inv in invoices}
    lines = list(uow.session.scalars(
        select(InvoiceLine).where(InvoiceLine.invoice_id.in_(list(by_id))).order_by(InvoiceLine.invoice_id, InvoiceLine.line_no)
    )) if by_id else []
    products_by_date: dict[date, set[uuid.UUID]] = defaultdict(set)
    for ln in lines:
        if ln.product_id is not None:
            products_by_date[by_id[ln.invoice_id].document_date].add(ln.product_id)  # type: ignore[index]
    costs = {d: _costs(uow, ids, d) for d, ids in products_by_date.items()}
    cells: dict[str, Decimal] = defaultdict(lambda: c.ZERO)
    missing = 0
    uncosted: list[UncostedLine] = []
    for ln in lines:
        inv = by_id[ln.invoice_id]
        day = inv.document_date
        assert day is not None
        pc = costs.get(day, {}).get(ln.product_id) if ln.product_id else None
        reason = None
        if ln.product_id is None:
            reason = "no_product"
        elif pc is None:
            reason = "missing"
        elif pc.unit_cost_currency != currency:
            reason = "currency_mismatch"
        elif pc.unit_code != ln.uom_code:
            reason = "unit_mismatch"
        if reason is None:
            cells[_month(day)] += quantize_money(Decimal(pc.unit_cost_amount) * Decimal(ln.quantity), currency)
            continue
        missing += 1
        if len(uncosted) < UNCOSTED_LIMIT:
            uncosted.append(UncostedLine(invoice_id=inv.id, document_number=inv.document_number, line_no=ln.line_no,
                                         description=ln.description, reason=reason))
    return dict(cells), missing, uncosted


def _other_currency_counts(uow: UnitOfWork, doc_type: str, date_from: date, date_to: date, currency: str) -> dict[str, int]:
    rows = uow.session.execute(
        select(Invoice.currency, func.count()).where(
            Invoice.company_id == uow.actor.company_id, Invoice.doc_type == doc_type,
            Invoice.status == InvoiceStatus.ISSUED.value, Invoice.document_date >= date_from,
            Invoice.document_date <= date_to, Invoice.currency != currency,
        ).group_by(Invoice.currency)
    ).all()
    return {cur: int(n) for cur, n in rows}


def _base_currency(uow: UnitOfWork) -> str:
    from app.platform.org.models import Company

    return uow.session.scalar(select(Company.base_currency).where(Company.id == uow.actor.company_id)) or "INR"


# ---- the report ------------------------------------------------------------------------------------------------------
def profit_and_loss(
    uow: UnitOfWork, date_from: date | None = None, date_to: date | None = None, currency: str | None = None
) -> PnlReport:
    from app.modules.expenses.service import paid_totals
    from app.modules.procurement.reports import vendor_bill_totals

    uow.actor.require(REPORT_READ)
    default_from, default_to = _default_range(uow)
    date_from, date_to = date_from or default_from, date_to or default_to
    if date_from > date_to:
        raise ValidationFailed(code="validation_failed", errors=[{"loc": ["from"], "code": "after_to"}])
    months = month_keys(date_from, date_to)
    if len(months) > MAX_MONTHS:
        raise ValidationFailed(code="validation_failed", errors=[{"loc": ["to"], "code": f"at_most_{MAX_MONTHS}_months"}])
    cur = currency or _base_currency(uow)
    if cur not in CURRENCY_EXPONENT:
        raise ValidationFailed(code="validation_failed", errors=[{"loc": ["currency"], "code": "currency_not_enabled"}])

    invoices = [i for i in _documents(uow, DocType.INVOICE.value, date_from, date_to) if i.currency == cur]
    credits = [i for i in _documents(uow, DocType.CREDIT_NOTE.value, date_from, date_to) if i.currency == cur]
    invoiced_cells: dict[str, Decimal] = defaultdict(lambda: c.ZERO)
    for inv in invoices:
        invoiced_cells[_month(inv.document_date)] += Decimal(inv.subtotal_amount)  # type: ignore[arg-type]
    credit_cells: dict[str, Decimal] = defaultdict(lambda: c.ZERO)
    for cn in credits:
        credit_cells[_month(cn.document_date)] += Decimal(cn.subtotal_amount)  # type: ignore[arg-type]
    invoiced = _row("invoiced", "Invoiced (net of tax)", months, invoiced_cells, cur)
    credit_notes = _row("credit_notes", "Credit notes", months, credit_cells, cur)
    net_sales = _combine("net_sales", "Sales", months, cur, [invoiced], [credit_notes])

    cogs_cells, missing, uncosted = _cost_of_goods(uow, invoices, cur)
    cost_of_goods = _row("cost_of_goods", "Cost of goods", months, cogs_cells, cur)
    gross_margin = _combine("gross_margin", "Gross margin", months, cur, [net_sales], [cost_of_goods])

    bills = vendor_bill_totals(uow, date_from, date_to, cur)
    by_vendor: dict[uuid.UUID, tuple[str, dict[str, Decimal]]] = {}
    for r in bills.rows:
        name, cells = by_vendor.setdefault(r.vendor_party_id, (r.vendor_name, defaultdict(lambda: c.ZERO)))
        cells[r.month] += r.amount
    vendor_rows = sorted((_row(f"vendor:{vid}", name, months, cells, cur) for vid, (name, cells) in by_vendor.items()),
                         key=lambda row: (-Decimal(row.total), row.label))
    vendor_total = _sum_rows("vendor_bills_total", "Vendor bills", months, cur, vendor_rows)

    paid = paid_totals(uow, date_from, date_to, cur)
    by_category: dict[str, tuple[str, dict[str, Decimal]]] = {}
    for m, items in paid.months.items():
        for item in items:
            _label, cells = by_category.setdefault(item.category, (item.label, defaultdict(lambda: c.ZERO)))
            cells[m] += Decimal(item.amount)
    claim_rows = sorted((_row(f"category:{code}", label, months, cells, cur) for code, (label, cells) in by_category.items()),
                        key=lambda row: (-Decimal(row.total), row.label))
    claims_total = _sum_rows("reimbursements_total", "Paid reimbursements", months, cur, claim_rows)
    net = _combine("net", "Net", months, cur, [gross_margin], [vendor_total, claims_total])

    others: dict[str, OtherCurrency] = {}
    for field_name, counts in (
        ("invoices", _other_currency_counts(uow, DocType.INVOICE.value, date_from, date_to, cur)),
        ("credit_notes", _other_currency_counts(uow, DocType.CREDIT_NOTE.value, date_from, date_to, cur)),
        ("vendor_bills", bills.other_currencies),
        ("reimbursements", paid.other_currencies),
    ):
        for other, n in counts.items():
            entry = others.setdefault(other, OtherCurrency(currency=other))  # type: ignore[arg-type]
            setattr(entry, field_name, n)

    report = PnlReport(
        currency=cur, date_from=date_from, date_to=date_to, months=months,  # type: ignore[arg-type]
        invoiced=invoiced, credit_notes=credit_notes, net_sales=net_sales, cost_of_goods=cost_of_goods,
        gross_margin=gross_margin, vendor_bills=vendor_rows, vendor_bills_total=vendor_total, reimbursements=claim_rows,
        reimbursements_total=claims_total, net=net, lines_without_cost=missing, uncosted_lines=uncosted,
        other_currencies=sorted(others.values(), key=lambda o: o.currency),
    )
    if uow.actor.can("pricing.cost.read"):
        uow.audit("finance.pnl.read", resource_type="finance.report", resource_label=f"P&L {months[0]}..{months[-1]} {cur}",
                  restricted_fields=["cost_of_goods", "gross_margin", "net"])
    return redact(report, uow.actor)  # type: ignore[no-any-return]

