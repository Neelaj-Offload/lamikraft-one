"""Marketplaces API (``/api/v1/marketplaces``): channels, listings, simulated orders (Demo), the sync and the
settlement reports (December scope L2)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response

from app.core.http.authz_decl import requires
from app.core.http.deps import Actor
from app.modules.marketplaces import gst_bill as gb
from app.modules.marketplaces import service as svc
from app.modules.marketplaces import settlements as st
from app.platform.uow import UnitOfWork

router = APIRouter(prefix="/marketplaces", tags=["marketplaces"])
CSV = "text/csv; charset=utf-8"


@router.get("/channels", openapi_extra=requires(svc.READ))
def list_channels(actor: Actor) -> list[svc.ChannelRead]:
    """Amazon, Flipkart, Pepperfry and the website, each in Demo or Live mode."""
    with UnitOfWork(actor) as uow:
        return svc.list_channels(uow)


@router.get("/setup", openapi_extra=requires(svc.READ))
def marketplace_setup(actor: Actor) -> svc.MarketplaceSetup:
    """Whether the channels exist yet (they need an active warehouse to ship from) and which platforms have their
    live credentials set on the server (true/false only, never the values)."""
    with UnitOfWork(actor) as uow:
        return svc.setup(uow)


@router.get("/channels/{channel_id}", openapi_extra=requires(svc.READ))
def get_channel(actor: Actor, channel_id: uuid.UUID) -> svc.ChannelDetail:
    return svc.get_channel(actor, channel_id)


@router.patch("/channels/{channel_id}", openapi_extra=requires(svc.MANAGE))
def update_channel(actor: Actor, channel_id: uuid.UUID, body: svc.ChannelUpdate) -> svc.ChannelDetail:
    with UnitOfWork(actor) as uow:
        svc.update_channel(uow, channel_id, body)
    return svc.get_channel(actor, channel_id)


@router.post("/channels/{channel_id}/listings", status_code=201, openapi_extra=requires(svc.MANAGE))
def create_listing(actor: Actor, channel_id: uuid.UUID, body: svc.ListingCreate) -> svc.ChannelDetail:
    """Map a channel SKU (and ASIN or listing id) to a catalogue product."""
    with UnitOfWork(actor) as uow:
        svc.create_listing(uow, channel_id, body)
    return svc.get_channel(actor, channel_id)


@router.patch("/listings/{listing_id}", openapi_extra=requires(svc.MANAGE))
def update_listing(actor: Actor, listing_id: uuid.UUID, body: svc.ListingUpdate) -> svc.ChannelDetail:
    with UnitOfWork(actor) as uow:
        ln = svc.update_listing(uow, listing_id, body)
        channel_id = ln.channel_id
    return svc.get_channel(actor, channel_id)


@router.post("/channels/{channel_id}/simulate-order", status_code=201, openapi_extra=requires(svc.RUN))
def simulate_order(actor: Actor, channel_id: uuid.UUID, body: svc.SimulatedOrder) -> svc.OrderRead:
    """Demo: an order arrives for one listing and takes its stock out."""
    with UnitOfWork(actor) as uow:
        return svc._order_read(svc.simulate_order(uow, channel_id, body))


@router.post("/orders/{order_id}/gst-bill", status_code=201, openapi_extra=requires(gb.INVOICE_CREATE, gb.READ))
def raise_gst_bill(actor: Actor, order_id: uuid.UUID, body: gb.GstBillCreate) -> gb.GstBillRead:
    """The company's own GST bill for a registered buyer of a posted order: finds the buyer by GSTIN or adds them as a
    domestic customer, then opens a draft invoice (Tally's series on issue) with the order's lines at the taxable
    prices given. Once per order; a cancelled bill frees it (409 ``already_billed`` otherwise)."""
    with UnitOfWork(actor) as uow:
        return gb.raise_gst_bill(uow, order_id, body)


@router.post("/channels/{channel_id}/sync", openapi_extra=requires(svc.RUN))
def sync_channel(actor: Actor, channel_id: uuid.UUID) -> svc.SyncSummary:
    """Fetch new orders (Live), post their stock out, then push the free quantity of every push-enabled listing."""
    with UnitOfWork(actor) as uow:
        return svc.sync_channel(uow, channel_id)


# ---- settlement reports ----------------------------------------------------------------------------------------
@router.get("/settlements/template.csv", openapi_extra=requires(st.READ), response_class=Response,
            responses={200: {"content": {CSV: {"schema": {"type": "string"}}}}})
def settlement_template(actor: Actor) -> Response:
    """The generic settlement template (Pepperfry, the website): order_id, sku, heading, amount, kind, quantity, date."""
    actor.require(st.READ)
    return Response(content=st.template_csv(), media_type=CSV, headers={
        "Content-Disposition": 'attachment; filename="settlement_template.csv"', "Cache-Control": "private, no-store",
    })


@router.get("/channels/{channel_id}/settlements", openapi_extra=requires(st.READ))
def list_settlements(actor: Actor, channel_id: uuid.UUID) -> list[st.SettlementRead]:
    """The channel's imported settlement reports, latest period first."""
    return st.list_settlements(actor, channel_id)


@router.post("/channels/{channel_id}/settlements", status_code=201, openapi_extra=requires(st.IMPORT))
def import_settlement(actor: Actor, channel_id: uuid.UUID, body: st.SettlementImport) -> st.SettlementDetail:
    """Read an uploaded settlement report (CSV, TXT or XLSX stored with ``POST /files?purpose=import``) with the
    channel's layout. Every amount keeps its heading; unmapped SKUs are listed. The same file imports once (409)."""
    with UnitOfWork(actor) as uow:
        settlement_id = st.import_settlement(uow, channel_id, body).id
    return st.get_settlement(actor, settlement_id)


@router.post("/channels/{channel_id}/settlements/fetch", openapi_extra=requires(st.IMPORT))
def fetch_settlements(actor: Actor, channel_id: uuid.UUID) -> st.SettlementFetchResult:
    """Live Amazon only: list the settlement reports Amazon generated (last 90 days), download the new ones and import
    each once (a report already imported, by report or by identical file, is skipped). 409 ``demo_mode`` in Demo,
    409 ``settlement_pull_unsupported`` for other platforms, 503 ``marketplace_unavailable`` when Amazon fails."""
    with UnitOfWork(actor) as uow:
        return st.fetch_settlements(uow, channel_id)


@router.get("/settlements/{settlement_id}", openapi_extra=requires(st.READ))
def get_settlement(actor: Actor, settlement_id: uuid.UUID) -> st.SettlementDetail:
    """Totals, the amount under each heading and the unmapped SKUs."""
    return st.get_settlement(actor, settlement_id)


@router.get("/settlements/{settlement_id}/by-product", openapi_extra=requires(st.READ))
def settlement_by_product(actor: Actor, settlement_id: uuid.UUID) -> st.SettlementReport:
    """Per product (and design no): units, gross sales, each deduction heading, other amounts and net payout."""
    return st.report_by_product(actor, settlement_id)
