"""The company's GST bill for a registered buyer of a marketplace order (meeting of 2026-12-08).

The marketplace bills every order; a registered buyer gets the company's own bill, raised in the ERP so it follows
Tally's invoice series. The buyer is found by GSTIN or added as a domestic customer, the bill is a draft invoice with
the order's lines at the taxable prices entered, and an order is billed once.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.errors import Conflict, Forbidden, ValidationFailed
from app.modules.finance.models import Invoice, InvoiceLine
from app.modules.marketplaces import gst_bill as gb
from app.modules.marketplaces import service as mk
from app.modules.marketplaces.models import MarketplaceOrder
from app.modules.parties.models import Party
from app.platform.uow import UnitOfWork
from app.seed.world import keys
from tests.integration.finance.world import FinWorld

pytestmark = pytest.mark.db
SAHIL, RAVI, MEERA, ANANYA = keys.USERS.SAHIL, keys.USERS.RAVI, keys.USERS.MEERA, keys.USERS.ANANYA
BUYER_GSTIN = "27AABCU9603R1ZM"


def _amazon_order(w: FinWorld, quantity: int) -> mk.OrderRead:
    with UnitOfWork(w.actor(SAHIL)) as uow:
        amazon = next(c for c in mk.list_channels(uow) if c.code == "amazon_in")
        if not any(ln.channel_sku == "LK-OAK-450" for ln in mk.get_channel(uow, amazon.id).listings):
            mk.create_listing(uow, amazon.id, mk.ListingCreate(product_id=w.ref("OAK_TRAY"), channel_sku="LK-OAK-450"))
    with UnitOfWork(w.actor(RAVI)) as uow:
        return mk._order_read(mk.simulate_order(uow, amazon.id, mk.SimulatedOrder(channel_sku="LK-OAK-450", quantity=quantity)))


def _bill(w: FinWorld, order_id: object, person: str = ANANYA, **body: object) -> gb.GstBillRead:
    data = {"buyer_name": "Shree Ganesh Interiors", "gstin": BUYER_GSTIN.lower(), "address_line": "12 MG Road",
            "city": "Pune", "state": "Maharashtra", "postal_code": "411001",
            "lines": [{"index": 0, "unit_price": "450"}], **body}
    with UnitOfWork(w.actor(person)) as uow:
        return gb.raise_gst_bill(uow, order_id, gb.GstBillCreate.model_validate(data))  # type: ignore[arg-type]


def test_a_registered_buyer_gets_a_draft_gst_bill_once(fin_world: FinWorld) -> None:
    w = fin_world
    order = _amazon_order(w, 2)
    assert order.status == "posted" and order.invoice_id is None

    with pytest.raises(Forbidden):  # sales cannot raise invoices
        _bill(w, order.id, MEERA)
    with pytest.raises(ValidationFailed) as excinfo:  # every billed line needs its taxable price
        _bill(w, order.id, lines=[{"index": 3, "unit_price": "450"}])
    assert {e["code"] for e in excinfo.value.extra["errors"]} == {"line_unpriced"}

    bill = _bill(w, order.id)
    assert bill.party_created and bill.invoice_path == f"/finance/invoices/{bill.invoice_id}"
    with w.system() as uow:
        invoice = uow.session.get(Invoice, bill.invoice_id)
        lines = list(uow.session.query(InvoiceLine).filter(InvoiceLine.invoice_id == bill.invoice_id))
        party = uow.session.get(Party, bill.party_id)
        stored = uow.session.get(MarketplaceOrder, order.id)
        assert invoice is not None and party is not None and stored is not None
        assert invoice.status == "draft" and invoice.party_id == bill.party_id and invoice.currency == "INR"
        assert invoice.customer_reference == f"Amazon India {order.external_order_id}"
        assert [(ln.product_id, Decimal(ln.quantity), Decimal(ln.unit_price)) for ln in lines] == [
            (w.ref("OAK_TRAY"), Decimal(2), Decimal(450))]
        assert party.legal_name == "Shree Ganesh Interiors" and party.market == "domestic"
        assert stored.invoice_id == bill.invoice_id
    assert mk.get_channel(w.actor(SAHIL), order.channel_id).orders[0].invoice_id == bill.invoice_id

    with pytest.raises(Conflict) as again:  # billed once
        _bill(w, order.id)
    assert again.value.code == "already_billed"

    second = _amazon_order(w, 1)  # the same buyer again: found by GSTIN, not added twice
    repeat = _bill(w, second.id, buyer_name="Shree Ganesh Interiors Pvt Ltd")
    assert (repeat.party_created, repeat.party_id) == (False, bill.party_id)
