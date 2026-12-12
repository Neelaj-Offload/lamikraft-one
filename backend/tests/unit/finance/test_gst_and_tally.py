"""Pure rules of December scope L5: GST state parsing, place of supply, the CGST/SGST split (halves always sum to the
tax, HALF_UP to the minor unit, the odd paisa on CGST), the invoice-series pattern rules, the ``{fy_short}`` token,
and the Tally sales-voucher row builder (layout, totals, export state, formula-inert cells)."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.modules.finance import gst, tally
from app.modules.finance.series import InvoicingSettings, pattern_problems
from app.platform.numbering.service import render


@pytest.mark.parametrize(
    ("text", "code"),
    [("27", "27"), ("7", "07"), ("MH", "27"), ("mh", "27"), ("Maharashtra", "27"), (" tamil  nadu ", "33"),
     ("Jammu & Kashmir", "01"), ("Andhra Pradesh", "37"), ("Orissa", "21"), ("TG", "36"), ("New Delhi", "07"),
     ("99", None), ("Bavaria", None), ("", None), (None, None)],
)
def test_state_code(text: str | None, code: str | None) -> None:
    assert gst.state_code(text) == code


def test_state_from_gstin() -> None:
    assert gst.state_from_gstin("24AABCN1234F1Z5") == "24"
    assert gst.state_from_gstin("99AABCN1234F1Z5") is None
    assert gst.state_from_gstin("not-a-gstin") is None and gst.state_from_gstin(None) is None


def test_place_of_supply() -> None:
    export = gst.place_of_supply(supplier_state="27", customer_country="DE", customer_state=None)
    assert export.treatment == gst.GstTreatment.EXPORT and export.place_of_supply is None and export.flags == ()
    intra = gst.place_of_supply(supplier_state="27", customer_country="IN", customer_state="27")
    assert intra.treatment == gst.GstTreatment.INTRA_STATE and intra.place_of_supply == "27"
    inter = gst.place_of_supply(supplier_state="27", customer_country="in", customer_state="24")
    assert inter.treatment == gst.GstTreatment.INTER_STATE
    missing = gst.place_of_supply(supplier_state="27", customer_country="IN", customer_state=None)
    assert missing.treatment == gst.GstTreatment.INTRA_STATE and missing.flags == ("customer_state_missing",)
    ruled = gst.place_of_supply(supplier_state=None, customer_country=None, customer_state="24",
                                missing_state_treatment="inter_state")
    assert ruled.treatment == gst.GstTreatment.INTER_STATE and ruled.flags == ("company_state_missing",)


@pytest.mark.parametrize("tax", ["0", "0.01", "0.05", "1.11", "30.24", "1000.07", "99999.99"])
def test_cgst_sgst_halves_sum_to_the_tax(tax: str) -> None:
    t = Decimal(tax)
    s = gst.split(t, "intra_state", "INR")
    assert s is not None and s.cgst + s.sgst == t and s.igst == 0 and s.total == t
    assert s.cgst - s.sgst in (Decimal(0), Decimal("0.01"))  # the odd paisa goes to CGST
    assert s.cgst == s.cgst.quantize(Decimal("0.01"))


def test_igst_takes_the_whole_tax_and_no_tax_means_no_split() -> None:
    s = gst.split(Decimal("30.25"), "inter_state", "INR")
    assert s is not None and (s.cgst, s.sgst, s.igst) == (0, 0, Decimal("30.25"))
    assert gst.split(None, "intra_state", "INR") is None
    parts, total = gst.split_lines([Decimal("0.05"), Decimal("0.05"), None], "intra_state", "INR")
    assert parts[2] is None and total is not None
    assert (total.cgst, total.sgst) == (Decimal("0.06"), Decimal("0.04")) and total.total == Decimal("0.10")
    assert gst.split_lines([None], "export", "EUR") == ([None], None)


def test_series_patterns() -> None:
    assert pattern_problems("INV-{fy}-{seq:04}", "financial_year") == []
    assert pattern_problems("CD/{seq:03}/{fy_short}", "financial_year") == []
    assert pattern_problems("LK{seq}", "never") == []
    assert pattern_problems("LK{seq}", "financial_year")  # needs {fy} to stay unique across years
    assert pattern_problems("LK-{fy}", "financial_year")  # no {seq}
    assert pattern_problems("LK-{fy}-{seq}", "never")  # "all" would print instead of a year
    assert pattern_problems("{seq}-{seq}-{fy}", "financial_year")
    assert pattern_problems("LK-{brand}-{fy}-{seq}", "financial_year")  # unknown token
    assert pattern_problems("ABCDEFGHIJKLMNOPQRSTUVWXYZ-{fy}-{seq:04}", "financial_year")  # too long for the column
    with pytest.raises(ValidationError):
        InvoicingSettings(invoice_number_pattern="INV {fy} {seq}")
    assert InvoicingSettings().invoice_number_pattern == "INV-{fy}-{seq:04}"


def test_fy_short_token() -> None:
    assert render("CD/{fy_short}/{seq:03}", seq=7, document_date=date(2026, 10, 12), period="2026-27", tokens={}) == "CD/26-27/007"
    assert render("X{fy_short}{seq}", seq=1, document_date=date(2026, 10, 12), period="all", tokens={}) == "Xall0001"


def _line(**over: object) -> tally.VoucherLine:
    base: dict[str, object] = dict(
        document_date=date(2026, 10, 12), document_number="INV-2026-27-0001", party_name="Kaveri Interiors",
        gstin="24AABCN1234F1Z5", treatment="inter_state", place_of_supply_code="24", ledger="Sales GST",
        item_code="LK-OT-0450", description="Oak tray", hsn="4421", quantity=Decimal("10.000000"), unit="pcs",
        rate=Decimal("24.0000"), taxable_value=Decimal("240.00"), cgst=Decimal(0), sgst=Decimal(0),
        igst=Decimal("43.20"), currency="INR",
    )
    base.update(over)
    return tally.VoucherLine(**base)  # type: ignore[arg-type]


def test_tally_row_layout_and_totals() -> None:
    rows = list(csv.reader(io.StringIO(tally.to_csv([_line(), _line(treatment="export", place_of_supply_code=None, gstin=None,
                                                                         igst=None, cgst=None, sgst=None)]).decode("utf-8-sig"))))
    assert rows[0] == list(tally.HEADERS)
    first = dict(zip(rows[0], rows[1], strict=True))
    assert first["Date"] == "2026-10-12" and first["Voucher type"] == "Sales" and first["State"] == "Gujarat"
    assert first["Item"] == "LK-OT-0450 · Oak tray" and first["Quantity"] == "10" and first["Total"] == "283.20"
    second = dict(zip(rows[0], rows[2], strict=True))
    assert second["State"] == "Export" and second["GSTIN"] == "" and second["IGST"] == "0" and second["Total"] == "240.00"


def test_tally_cells_are_formula_inert() -> None:
    content = tally.to_csv([_line(party_name="=HYPERLINK(\"http://x\")", description="+SUM(A1)", item_code=None)])
    [_, row] = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
    assert row[3].startswith("'=") and row[7].startswith("'+")
