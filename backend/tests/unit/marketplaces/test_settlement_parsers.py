"""Settlement report parsers (December scope L2): Amazon flat file v2, Flipkart settlement report, generic template.

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L2). Fixture files: tests/fixtures/settlements.
"""

from __future__ import annotations

import io
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from app.modules.imports.readers import read_file
from app.modules.marketplaces import settlement_parsers as sp

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "settlements"


def _parse(parser: str, name: str) -> sp.ParsedSettlement:
    data = (FIXTURES / name).read_bytes()
    sheet = read_file(data, name)
    return sp.parse(parser, sheet.headers, sheet.rows)


def _by_kind(parsed: sp.ParsedSettlement) -> dict[str, Decimal]:
    out: dict[str, Decimal] = defaultdict(Decimal)
    for line in parsed.lines:
        out[line.kind] += line.amount
    return out


def _units(parsed: sp.ParsedSettlement, sku: str) -> Decimal:
    return sum((ln.quantity or Decimal(0) for ln in parsed.lines if ln.sku == sku), Decimal(0))


def test_amazon_flat_file_v2() -> None:
    parsed = _parse("amazon", "amazon_flat_file_v2.txt")
    assert parsed.errors == []
    assert (parsed.external_ref, parsed.currency) == ("12345678901", "INR")
    assert (parsed.period_from, parsed.period_to) == (date(2026, 10, 1), date(2026, 10, 14))
    totals = _by_kind(parsed)
    assert (totals["sale"], totals["deduction"], totals["other"]) == (Decimal("1480.00"), Decimal("-445.00"), Decimal("50.00"))
    assert sum(totals.values()) == Decimal("1085.00")  # the report's total-amount
    # headings kept as written; the summary row adds no line
    assert {ln.heading for ln in parsed.lines} >= {"Principal", "Tax", "Commission", "FBA Pick & Pack Fee", "TCS-IGST",
                                                   "Cost of Advertising", "Reserve release"}
    assert len(parsed.lines) == 13
    # units once per order item (Principal and Tax both carry quantity-purchased), refunds negative
    assert _units(parsed, "LK-OAK-450") == Decimal(1)
    assert _units(parsed, "LK-MT-300") == Decimal(1)
    advertising = next(ln for ln in parsed.lines if ln.heading == "Cost of Advertising")
    assert (advertising.kind, advertising.sku, advertising.posted_on) == ("deduction", None, date(2026, 10, 10))


def test_flipkart_settlement_report_skips_title_rows_and_aggregates() -> None:
    parsed = _parse("flipkart", "flipkart_settlement.csv")
    assert parsed.errors == [] and parsed.external_ref == "NEFT0001"
    totals = _by_kind(parsed)
    assert (totals["sale"], totals["deduction"]) == (Decimal("600.00"), Decimal("-290.00"))
    assert sum(totals.values()) == Decimal("310.00")  # = the two Settlement Value cells
    headings = {ln.heading for ln in parsed.lines}
    assert "Commission (Rs.)" in headings and "Fixed Fee  (Rs.)" in headings and "GST on MP Fees (Rs.)" in headings
    # components present: the Marketplace Fee and Taxes aggregates are not counted again; rates are not amounts
    assert not headings & {"Marketplace Fee (Rs.)", "Taxes (Rs.)", "Commission Rate (%)", "Settlement Value (Rs.)"}
    assert _units(parsed, "FK-OAK") == Decimal(1)  # 2 sold, 1 refunded
    assert (parsed.period_from, parsed.period_to) == (date(2026, 10, 10), date(2026, 10, 12))


def test_flipkart_from_xlsx_with_only_aggregates() -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Order ID", "Seller SKU", "Quantity", "Sale Amount (Rs.)", "Marketplace Fee (Rs.)", "Taxes (Rs.)",
               "Shopsy Marketing Fee (Rs.)"])
    ws.append(["OD1", "FK-OAK", 3, 1500, -210.5, -30, -12])
    buffer = io.BytesIO()
    wb.save(buffer)
    sheet = read_file(buffer.getvalue(), "flipkart.xlsx")
    parsed = sp.parse_flipkart(sheet.headers, sheet.rows)
    amounts = {ln.heading: (ln.kind, ln.amount) for ln in parsed.lines}
    assert amounts == {
        "Sale Amount (Rs.)": ("sale", Decimal(1500)),
        "Marketplace Fee (Rs.)": ("deduction", Decimal("-210.5")),
        "Taxes (Rs.)": ("deduction", Decimal(-30)),
        "Shopsy Marketing Fee (Rs.)": ("deduction", Decimal(-12)),
    }
    assert _units(parsed, "FK-OAK") == Decimal(3)


def test_generic_template_infers_kinds() -> None:
    parsed = _parse("generic", "generic_template.csv")
    assert parsed.errors == []
    kinds = {ln.heading: ln.kind for ln in parsed.lines}
    assert kinds == {"Sale": "sale", "Commission": "deduction", "Shipping": "deduction", "Payment gateway fee": "deduction",
                     "Reimbursement": "other"}
    totals = _by_kind(parsed)
    assert (totals["sale"], totals["deduction"], totals["other"]) == (Decimal("1200.00"), Decimal("-260.00"), Decimal("30.00"))
    assert _units(parsed, "PF-OAK") == Decimal(2)
    assert (parsed.period_from, parsed.period_to) == (date(2026, 10, 5), date(2026, 10, 7))


def test_wrong_layout_and_bad_rows() -> None:
    sheet = read_file((FIXTURES / "generic_template.csv").read_bytes(), "generic_template.csv")
    with pytest.raises(sp.SettlementFormatError, match="Amazon"):
        sp.parse_amazon(sheet.headers, sheet.rows)
    bad = read_file(b"order_id,sku,heading,amount,kind\n1,A,Sale,12x,\n2,B,Fee,-3,refund\n3,C,,5,\n", "bad.csv")
    parsed = sp.parse_generic(bad.headers, bad.rows)
    assert [row for row, _ in parsed.errors] == [2, 3, 4] and parsed.lines == []


@pytest.mark.parametrize(
    ("text", "value"),
    [("1,234.50", Decimal("1234.50")), ("(12.50)", Decimal("-12.50")), ("₹ 99", Decimal(99)), ("Rs. -5", Decimal(-5)),
     ("", None), ("-", None), ("1,00,000", Decimal(100000))],
)
def test_parse_amount(text: str, value: Decimal | None) -> None:
    assert sp.parse_amount(text) == value


def test_parse_date_and_parser_for() -> None:
    assert sp.parse_date("05.10.2026 10:00:00 UTC") == date(2026, 10, 5)
    assert sp.parse_date("2026-10-05T10:00:00+00:00") == date(2026, 10, 5)
    assert sp.parse_date("Oct 5, 2026") == date(2026, 10, 5)
    assert sp.parse_date("soon") is None
    assert [sp.parser_for(k) for k in ("amazon", "flipkart", "pepperfry", "website")] == ["amazon", "flipkart", "generic", "generic"]
