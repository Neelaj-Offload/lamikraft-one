"""December scope L5 on the finance world: the GST split stored at issue (export → IGST, same state → CGST + SGST
halves, other state → IGST, a missing state → the company's rule plus a flag), frozen with the invoice and printed;
the invoice number series setting (pattern, Tally alignment, never backwards); the Tally sales-voucher CSV (one row
per invoice line, registered-only filter, formula-inert, finance only); the order margin (redacted without
``pricing.cost.read``, lines without a cost of record flagged)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import date
from decimal import Decimal

import pytest
from pypdf import PdfReader
from sqlalchemy import update
from sqlalchemy.exc import DBAPIError

from app.core.errors import Forbidden, ValidationFailed
from app.modules.finance import documents, invoices, margin, series, tally
from app.modules.finance.models import Invoice, InvoiceLine
from app.modules.finance.schemas import InvoiceSeriesUpdate
from app.modules.parties.models import Party, PartyAddress, PartyTaxIdentifier
from app.modules.pricing import service as pricing
from app.modules.pricing.schemas import ProductCostCreate
from tests.integration.finance.world import ANANYA, MEERA, SAHIL, FinWorld

pytestmark = pytest.mark.db
DAY = date(2026, 10, 12)  # the fixture clock's business day


def _indian(w: FinWorld, party: str = "NORDHAUS", *, region: str | None, gstin: str | None = None) -> None:
    """Make a fixture customer an Indian one (billing state ``region``, optional GSTIN) for the GST cases."""
    pid = w.ref(party)
    with w.system() as uow:
        uow.session.execute(update(Party).where(Party.id == pid).values(country_code="IN"))
        uow.session.execute(update(PartyAddress).where(PartyAddress.party_id == pid).values(country_code="IN", region=region))
        if gstin:
            p = uow.session.get(Party, pid)
            assert p is not None
            uow.add(PartyTaxIdentifier(id=uuid.uuid7(), company_id=p.company_id, party_id=pid, scheme="gstin",
                                       value=gstin, country_code="IN"))


def _issued(w: FinWorld, qty: str = "10") -> object:
    w.configure_identity()  # company GSTIN 27… → Maharashtra
    if "FIN_PROFILE" not in w.ctx.refs:
        w.ctx.refs["FIN_PROFILE"] = w.verified_profile(rate="18")
    return w.issued_invoice(qty)


def _settings(w: FinWorld, **changes: object) -> object:
    with w.uow(ANANYA, step_up=True) as uow:
        current = series.read(uow)
        body = {"expected_version": current.version, "invoice_number_pattern": current.invoice_number_pattern,
                "invoice_number_reset": current.invoice_number_reset,
                "missing_state_treatment": current.missing_state_treatment, **changes}
        return series.update(uow, InvoiceSeriesUpdate.model_validate(body))


# ---- GST split -------------------------------------------------------------------------------------------------------
def test_export_invoice_stores_igst_and_is_frozen(fin_world: FinWorld) -> None:
    w = fin_world
    inv = _issued(w)  # Nordhaus, Germany
    g = inv.gst
    assert g is not None and g.stored and g.treatment == "export" and g.place_of_supply is None
    assert g.supplier_state_code == "27" and g.flags == []
    assert inv.tax is not None and inv.tax.amount > 0
    assert g.igst is not None and g.igst.amount == inv.tax.amount and g.cgst.amount == 0 and g.sgst.amount == 0
    assert all(ln.igst_amount is not None and ln.igst_amount.amount == ln.tax_amount.amount for ln in inv.lines)
    with w.system() as uow:
        for stmt in (update(Invoice).where(Invoice.id == inv.id).values(gst_treatment="intra_state"),
                     update(Invoice).where(Invoice.id == inv.id).values(igst_amount=Decimal(0)),
                     update(InvoiceLine).where(InvoiceLine.invoice_id == inv.id).values(igst_amount=Decimal(0))):
            with pytest.raises(DBAPIError), uow.session.begin_nested():
                uow.session.execute(stmt)


def test_same_state_splits_into_cgst_and_sgst_halves_and_prints(fin_world: FinWorld) -> None:
    w = fin_world
    _indian(w, region="Maharashtra")
    inv = _issued(w, "7")  # EUR 24 × 7 = 168.00, 18 % = 30.24 → 15.12 + 15.12
    g = inv.gst
    assert g.treatment == "intra_state" and g.place_of_supply_code == "27" and g.place_of_supply == "Maharashtra"
    assert g.igst.amount == 0 and g.cgst.amount + g.sgst.amount == inv.tax.amount
    assert abs(g.cgst.amount - g.sgst.amount) <= Decimal("0.01")
    for ln in inv.lines:
        assert ln.cgst_amount.amount + ln.sgst_amount.amount == ln.tax_amount.amount and ln.igst_amount.amount == 0
    with w.uow(ANANYA) as uow:
        pdf = documents.render(uow, invoices.get_invoice(uow, inv.id))
    text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf)).pages)
    assert "CGST 9%" in text and "SGST 9%" in text and "Maharashtra" in text and "IGST" not in text


def test_other_state_is_igst_and_the_gstin_state_wins(fin_world: FinWorld) -> None:
    w = fin_world
    _indian(w, region="Maharashtra", gstin="24AABCN1234F1Z5")  # address says Maharashtra, GSTIN says Gujarat
    inv = _issued(w)
    assert inv.gst.treatment == "inter_state" and inv.gst.place_of_supply_code == "24"
    assert inv.gst.igst.amount == inv.tax.amount and inv.gst.cgst.amount == 0


def test_missing_state_follows_the_company_rule_and_is_flagged(fin_world: FinWorld) -> None:
    w = fin_world
    _indian(w, region=None)
    w.configure_identity()
    ids = w.delivered("4")
    profile = w.verified_profile(rate="18")
    draft = w.draft(challan_id=ids["challan_id"], tax_profile_id=profile)
    assert draft.gst is not None and not draft.gst.stored
    assert draft.gst.treatment == "intra_state" and draft.gst.flags == ["customer_state_missing"]
    _settings(w, missing_state_treatment="inter_state")
    again = w.get(draft.id)
    assert again.gst.treatment == "inter_state" and again.gst.flags == ["customer_state_missing"]
    w.act(ANANYA, draft.id, "submit")
    w.act(SAHIL, draft.id, "approve")
    issued = w.act(ANANYA, draft.id, "issue").detail
    assert issued.gst.stored and issued.gst.treatment == "inter_state" and issued.gst.flags == ["customer_state_missing"]


# ---- invoice number series -------------------------------------------------------------------------------------------
def test_series_follows_the_setting_aligns_forward_only_and_rejects_bad_patterns(fin_world: FinWorld) -> None:
    w = fin_world
    with w.uow(ANANYA) as uow:
        default = series.read(uow)
    assert default.invoice_number_pattern == "INV-{fy}-{seq:04}" and default.version == 0 and default.period == "2026-27"
    out = _settings(w, invoice_number_pattern="LK/{fy_short}/{seq:03}", next_number=41)
    assert out.next_number == 41 and out.next_document_number == "LK/26-27/041" and out.version == 1
    inv = _issued(w)
    assert inv.document_number == "LK/26-27/041"
    out = _settings(w, invoice_number_pattern="LK/{fy_short}/{seq:03}", next_number=5)  # never backwards
    assert out.next_number == 42
    with pytest.raises(ValidationFailed):
        _settings(w, invoice_number_pattern="LK-{seq:04}")  # restarts every year without {fy}
    with pytest.raises(ValidationFailed):
        _settings(w, invoice_number_pattern="LK {fy} {seq}")
    with pytest.raises(Forbidden), w.uow(MEERA) as uow:
        series.update(uow, InvoiceSeriesUpdate(expected_version=1, invoice_number_pattern="X-{fy}-{seq}"))


# ---- Tally CSV -------------------------------------------------------------------------------------------------------
def _rows(content: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))


def test_tally_csv_one_row_per_line_registered_filter_and_formula_inert(fin_world: FinWorld) -> None:
    w = fin_world
    _indian(w, region="Gujarat")
    with w.system() as uow:
        uow.session.execute(update(Party).where(Party.id == w.ref("NORDHAUS")).values(legal_name="=HYPERLINK(\"x\")"))
    inv = _issued(w, "6")
    with w.uow(ANANYA) as uow:
        name, content = tally.export(uow, DAY.replace(day=1), DAY.replace(day=31))
    rows = _rows(content)
    assert rows[0] == list(tally.HEADERS) and name.startswith("tally-sales-2026-10-01")
    body = [r for r in rows[1:] if r[2] == inv.document_number]
    assert len(body) == len(inv.lines)
    head = dict(zip(rows[0], body[0], strict=True))
    assert head["Voucher type"] == "Sales" and head["Date"] == DAY.isoformat() and head["State"] == "Gujarat"
    assert head["Party name"].startswith("'=")  # formula-inert
    assert Decimal(head["IGST"]) == inv.lines[0].tax_amount.amount and Decimal(head["CGST"]) == 0
    assert Decimal(head["Total"]) == Decimal(head["Taxable value"]) + Decimal(head["IGST"])
    with w.uow(ANANYA) as uow:
        _, registered = tally.export(uow, DAY, DAY, registered_only=True)
    assert all(r[2] != inv.document_number for r in _rows(registered)[1:])  # no GSTIN on the invoice
    with w.uow(ANANYA) as uow:
        _, outside = tally.export(uow, date(2026, 9, 1), date(2026, 9, 30))
    assert len(_rows(outside)) == 1
    with pytest.raises(ValidationFailed), w.uow(ANANYA) as uow:
        tally.export(uow, DAY, date(2026, 10, 1))
    with pytest.raises(Forbidden), w.uow(MEERA) as uow:
        tally.export(uow, DAY, DAY)


def test_tally_registered_only_keeps_gstin_customers(fin_world: FinWorld) -> None:
    w = fin_world
    _indian(w, region="Maharashtra", gstin="27AABCN1234F1Z5")
    inv = _issued(w, "3")
    with w.uow(ANANYA) as uow:
        _, content = tally.export(uow, DAY, DAY, registered_only=True)
    [row] = [r for r in _rows(content)[1:] if r[2] == inv.document_number]
    head = dict(zip(tally.HEADERS, row, strict=True))
    assert head["GSTIN"] == "27AABCN1234F1Z5" and head["State"] == "Maharashtra"
    assert Decimal(head["CGST"]) + Decimal(head["SGST"]) == inv.lines[0].tax_amount.amount and Decimal(head["IGST"]) == 0


# ---- order margin ----------------------------------------------------------------------------------------------------
def test_order_margin_redacted_without_cost_read_and_flags_lines_without_cost(fin_world: FinWorld) -> None:
    w = fin_world
    with w.uow(ANANYA) as uow:
        pricing.record_product_cost(uow, w.ref("OAK_TRAY"), ProductCostCreate(
            unit_cost_amount=Decimal("18"), unit_cost_currency="EUR", unit_code="pcs", effective_from=date(2026, 1, 1)))
    order_id = w.order(MEERA, w.won_quote(MEERA, "NORDHAUS", ("OAK_TRAY", "240"), ("MAPLE_TRIVET", "600")))
    with w.uow(SAHIL) as uow:
        full = margin.order_margin(uow, order_id)
    assert full.revenue is not None and full.cost is not None and full.margin is not None
    assert full.cost.amount == Decimal("4320") and full.margin.amount == full.revenue.amount - full.cost.amount
    assert full.margin_percent == ((full.revenue.amount - full.cost.amount) * 100 / full.revenue.amount).quantize(Decimal("0.01"))
    assert full.lines_without_cost == 1 and {ln.cost_status for ln in full.lines} == {"ok", "missing"}
    with w.uow(MEERA) as uow:  # sales reads the order, not its costs
        seen = margin.order_margin(uow, order_id)
        listed = margin.order_margins(uow, [order_id, uuid.uuid7()])
    assert seen.margin is None and seen.cost is None and seen.revenue is None and seen.margin_percent is None
    assert {"margin", "cost", "revenue", "margin_percent"} <= set(seen.redacted_fields)
    assert [x.order_id for x in listed] == [order_id] and listed[0].margin_percent is None
    with w.uow(ANANYA) as uow:
        [row] = margin.order_margins(uow, [order_id])
    assert row.margin_percent == full.margin_percent and row.lines_without_cost == 1
