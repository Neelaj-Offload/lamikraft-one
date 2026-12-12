"""The profit and loss (``finance.report.read``) on a real world: an issued EUR invoice (100 oak trays at EUR 24) and a
credit note for 10 of them, a cost of record for the trays, a vendor bill from Kaveri and a paid reimbursement, in
monthly columns; one currency at a time (others counted, never converted); cost, gross margin and net redacted
without ``pricing.cost.read``; refused without the report key."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import MappingProxyType

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.errors import Forbidden, ValidationFailed
from app.core.http.deps import get_actor
from app.modules.finance import invoices, pnl
from app.modules.finance.schemas import CreditNoteCreate, CreditNoteLineIn
from app.modules.pricing import service as pricing
from app.modules.pricing.schemas import ProductCostCreate
from app.platform.authz.context import ActorContext
from app.platform.uow import UnitOfWork
from app.seed.context import D0
from tests.integration.catalogue.world import World
from tests.integration.expenses.world import ExpWorld
from tests.integration.finance.world import ANANYA, MEERA, SAHIL, FinWorld
from tests.integration.procurement.world import PqlWorld, build_pql_world
from tests.integration.sales.http import api_app  # noqa: F401

pytestmark = pytest.mark.db

SEP, OCT = "2026-09", "2026-10"
FROM, TO = date(2026, 9, 1), date(2026, 10, 31)


class PnlWorld(FinWorld, PqlWorld):
    def report(self, person: str = ANANYA, currency: str | None = None, actor: ActorContext | None = None) -> pnl.PnlReport:
        with UnitOfWork(actor or self.actor(person), clock=self.ctx.clock) as uow:
            return pnl.profit_and_loss(uow, FROM, TO, currency)


@pytest.fixture
def pnl_world(personas: World) -> PnlWorld:
    base = build_pql_world(personas)
    w = PnlWorld(base.company_id, base.branch_id, base.ctx, base.actors)
    w.configure_identity()
    inv = w.issued_invoice("100")  # EUR 2,400.00 net, dated D0 (October)
    line = inv.lines[0]
    with w.uow(ANANYA) as uow:
        pricing.record_product_cost(uow, line.product_id, ProductCostCreate(  # type: ignore[arg-type]
            unit_cost_amount=Decimal("15.0000"), unit_cost_currency="EUR", unit_code=line.uom_code,  # type: ignore[arg-type]
            effective_from=(D0 - timedelta(days=30)).date()))
    with w.uow(ANANYA) as uow:
        cn_id = invoices.create_credit_note(uow, CreditNoteCreate(
            original_invoice_id=inv.id, reason_code="damaged",
            lines=[CreditNoteLineIn(invoice_line_id=line.id, quantity=Decimal(10))])).id
    w.act(ANANYA, cn_id, "submit")
    w.act(SAHIL, cn_id, "approve")
    assert w.act(ANANYA, cn_id, "issue").issued
    po_id = w.issued_po(("OAK_TRAY", "48", "300"), expected=D0.date())
    po_line = w.po_lines(po_id)[0]
    w.bill(po_id, "KAV-2026-77", (1, "48", str(po_line.unit_price)))
    claims = ExpWorld(w.company_id, w.branch_id, w.ctx, w.actors)
    claim = claims.claim(MEERA, amount="640.00", submit=True)
    claims.act(SAHIL, claim.id, "approve")
    claims.act(ANANYA, claim.id, "pay")
    w.ctx.refs["PNL_BILL_SUBTOTAL"] = po_line.unit_price * 48  # type: ignore[assignment]
    w.ctx.refs["PNL_PO_CURRENCY"] = w.po(po_id).currency  # type: ignore[assignment]
    return w


def _amounts(row: pnl.PnlRow) -> list[Decimal]:
    return [Decimal(a) for a in row.amounts]


def test_eur_profit_and_loss_by_month(pnl_world: PnlWorld) -> None:
    w = pnl_world
    r = w.report(currency="EUR")
    assert r.months == [SEP, OCT] and r.currency == "EUR"
    assert _amounts(r.invoiced) == [Decimal(0), Decimal("2400.00")]
    assert _amounts(r.credit_notes) == [Decimal(0), Decimal("240.00")]
    assert _amounts(r.net_sales) == [Decimal(0), Decimal("2160.00")] and Decimal(r.net_sales.total) == Decimal("2160.00")
    assert r.cost_of_goods is not None and Decimal(r.cost_of_goods.total) == Decimal("1500.00")  # 100 x EUR 15
    assert r.gross_margin is not None and _amounts(r.gross_margin) == [Decimal(0), Decimal("660.00")]
    assert r.lines_without_cost == 0 and r.uncosted_lines == []
    # the bill and the reimbursement are not in EUR: counted, not converted
    assert r.reimbursements == [] and Decimal(r.reimbursements_total.total) == 0
    others = {o.currency: o for o in r.other_currencies}
    assert others["INR"].reimbursements == 1
    if w.ctx.refs["PNL_PO_CURRENCY"] == "EUR":
        assert Decimal(r.vendor_bills_total.total) == Decimal(w.ctx.refs["PNL_BILL_SUBTOTAL"]).quantize(Decimal("0.01"))
    else:
        assert r.vendor_bills == [] and others[w.ctx.refs["PNL_PO_CURRENCY"]].vendor_bills == 1  # type: ignore[index]
    assert r.net is not None and Decimal(r.net.total) == Decimal("660.00") - Decimal(r.vendor_bills_total.total)
    assert r.redacted_fields == []


def test_base_currency_holds_bills_and_paid_reimbursements(pnl_world: PnlWorld) -> None:
    w = pnl_world
    r = w.report()  # the company's base currency
    assert r.currency == "INR" and Decimal(r.net_sales.total) == 0
    assert [row.label for row in r.reimbursements] == ["Travel"]
    assert _amounts(r.reimbursements[0]) == [Decimal(0), Decimal("640.00")]
    assert {o.currency: o.invoices for o in r.other_currencies}.get("EUR") == 1
    assert {o.currency: o.credit_notes for o in r.other_currencies}.get("EUR") == 1
    if w.ctx.refs["PNL_PO_CURRENCY"] == "INR":
        [bill_row] = r.vendor_bills
        assert Decimal(bill_row.total) == Decimal(w.ctx.refs["PNL_BILL_SUBTOTAL"]).quantize(Decimal("0.01"))  # type: ignore[arg-type]
    assert r.net is not None
    assert Decimal(r.net.total) == -(Decimal(r.vendor_bills_total.total) + Decimal("640.00"))


def test_cost_figures_are_redacted_and_the_report_is_gated(pnl_world: PnlWorld) -> None:
    w = pnl_world
    sahil = w.actor(SAHIL)
    no_cost = sahil.with_(permissions=MappingProxyType({k: v for k, v in sahil.permissions.items() if k != "pricing.cost.read"}))
    r = w.report(currency="EUR", actor=no_cost)
    assert r.cost_of_goods is None and r.gross_margin is None and r.net is None
    assert r.redacted_fields == ["cost_of_goods", "gross_margin", "net"]
    assert Decimal(r.net_sales.total) == Decimal("2160.00")
    with pytest.raises(Forbidden):
        w.report(MEERA)
    with UnitOfWork(w.actor(ANANYA), clock=w.ctx.clock) as uow, pytest.raises(ValidationFailed):
        pnl.profit_and_loss(uow, date(2024, 1, 1), date(2026, 10, 31))  # more than 24 months
    with UnitOfWork(w.actor(ANANYA), clock=w.ctx.clock) as uow, pytest.raises(ValidationFailed):
        pnl.profit_and_loss(uow, TO, FROM)


def test_http_route(api_app: FastAPI, pnl_world: PnlWorld) -> None:  # noqa: F811
    w = pnl_world

    def resolve(request: Request) -> ActorContext:
        return w.actor(request.headers.get("x-test-persona", ANANYA))

    api_app.dependency_overrides[get_actor] = resolve
    try:
        with TestClient(api_app, headers={"Origin": get_settings().public_origin}) as client:
            ok = client.get("/api/v1/finance/pnl", params={"from": "2026-09-01", "to": "2026-10-31", "currency": "EUR"})
            assert ok.status_code == 200, ok.text
            body = ok.json()
            assert body["months"] == [SEP, OCT] and body["net_sales"]["total"] == "2160.00"
            denied = client.get("/api/v1/finance/pnl", headers={"x-test-persona": MEERA})
            assert denied.status_code == 403
    finally:
        api_app.dependency_overrides.clear()
