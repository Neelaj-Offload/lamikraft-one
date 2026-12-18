"""Marketplace channels, listings, order import and the stock sync (module 5, December scope L2).

Free quantity for a channel = ONLINE on hand (cartons blocked for the marketplaces) + inventory available to sell in
the channel's warehouse; sample and exhibition stock never count. An imported order moves stock to the company
customer location in one posting (source ``marketplace_order``), exactly once per external order, taking the ONLINE
stock first and then the inventory (STOCK). An order whose SKU is not mapped, or whose free stock is short, is kept as
``needs_attention`` with the reason. A set (catalogue ``item_class = 'set'``) is built from its parts: its free quantity
is the minimum over its parts of floor(free(part) / quantity per set), and an order line for a set posts its parts
(ONLINE first per part; a short part holds the order naming the set SKU and the part). The sync then pushes the free
quantity of every push-enabled listing through the
channel's low-stock rules: below ``pause_below`` it sends 0 (``paused_low_stock``), below ``flag_below`` it sends the
quantity and flags ``low_stock``, otherwise ``ok``.
Specs: docs/superpowers/specs/2026-11-25-marketplace-sync-design.md, 2026-12-12-december-scope-design.md (L2),
2026-12-14-marketplace-catalogue-go-live-design.md (2. Marketplace sync understands sets)
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal
from typing import Annotated, Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm.attributes import flag_modified

from app.core.db.base import new_id
from app.core.errors import AppError, Conflict, NotFound, ValidationFailed
from app.core.http.capabilities import Capability
from app.core.money import DecimalStr
from app.modules.catalogue import service as catalogue
from app.modules.catalogue.models import Product
from app.modules.inventory.enums import LocationType
from app.modules.inventory.locations import company_location, default_location
from app.modules.inventory.models import Location, StockBalance, StockSummary, Warehouse
from app.modules.inventory.posting import PostingLine, PostingRequest, post_movement
from app.modules.marketplaces.adapters import (
    AdapterError,
    ExternalLine,
    ExternalOrder,
    PushSkipped,
    adapter_for,
    live_configured,
)
from app.modules.marketplaces.models import MarketplaceChannel, MarketplaceListing, MarketplaceOrder
from app.platform.service import query
from app.platform.uow import UnitOfWork

READ = "marketplaces.channel.read"
MANAGE = "marketplaces.channel.manage"
RUN = "marketplaces.channel.run"
SETTLEMENT_IMPORT = "marketplaces.settlement.import"
SOURCE = "marketplace_order"
ONLINE = "online"
StockState = Literal["ok", "low_stock", "paused_low_stock"]
THRESHOLD_MAX = Decimal(1_000_000)
DEFAULT_CHANNELS = (
    ("amazon_in", "Amazon India", "amazon"),
    ("flipkart", "Flipkart", "flipkart"),
    ("pepperfry", "Pepperfry", "pepperfry"),
    ("website", "Website", "website"),
)

Sku = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


# ---- schemas -------------------------------------------------------------------------------------------------
class ChannelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    mode: Literal["demo", "live"] | None = None
    warehouse_id: uuid.UUID | None = None
    is_active: bool | None = None
    #: low-stock rules: flag a listing below ``flag_below``, push 0 below ``pause_below``
    flag_below: DecimalStr | None = None
    pause_below: DecimalStr | None = None


class ListingCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: uuid.UUID
    channel_sku: Sku
    external_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None
    product_type: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None
    push_stock: bool = True


class ListingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    external_id: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None
    product_type: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None
    push_stock: bool | None = None
    is_active: bool | None = None


class SimulatedOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel_sku: Sku
    quantity: int = Field(ge=1, le=1000)


class ListingRead(BaseModel):
    id: uuid.UUID
    channel_id: uuid.UUID
    product_id: uuid.UUID
    product_key: str
    product_name: str
    channel_sku: str
    external_id: str | None
    product_type: str | None
    push_stock: bool
    is_active: bool
    #: ONLINE on hand + inventory available in the channel warehouse; for a set, the whole sets its parts allow
    free_quantity: str
    #: the part of the free quantity that is ONLINE stock
    online_quantity: str
    #: from the last push: ok / low_stock / paused_low_stock (None until the first push)
    stock_state: StockState | None
    last_pushed_qty: str | None
    last_pushed_at: datetime | None
    last_push_error: str | None
    #: why stock cannot be sent to the platform yet (Flipkart FSN or Amazon product type missing); None when it can
    push_blocker: str | None = None
    version: int


class OrderRead(BaseModel):
    id: uuid.UUID
    channel_id: uuid.UUID
    external_order_id: str
    ordered_at: datetime
    status: Literal["posted", "needs_attention", "cancelled"]
    lines: list[dict[str, Any]]
    attention_reason: str | None
    posting_id: uuid.UUID | None
    is_demo: bool
    #: the company GST bill raised for a registered buyer (a finance invoice), if any
    invoice_id: uuid.UUID | None = None


class ChannelRead(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    kind: str
    mode: Literal["demo", "live"]
    warehouse_id: uuid.UUID
    warehouse_code: str
    is_active: bool
    #: the platform's live credentials are set in the server environment (never their values)
    live_available: bool
    last_synced_at: datetime | None
    last_sync_summary: dict[str, Any] | None
    listing_count: int
    attention_count: int
    #: active listings flagged low or paused at the last push
    low_stock_count: int
    flag_below: str
    pause_below: str
    version: int
    capabilities: dict[str, Capability]


class ChannelDetail(ChannelRead):
    listings: list[ListingRead]
    orders: list[OrderRead]


class SyncSummary(BaseModel):
    channel_id: uuid.UUID
    mode: str
    orders_fetched: int
    orders_posted: int
    orders_held: int
    listings_pushed: int
    push_errors: list[str]
    #: listings not sent because they are incomplete (no FSN on Flipkart, no product type on Amazon), with the reason
    push_skipped: list[str] = Field(default_factory=list)
    error: str | None = None


class MarketplaceSetup(BaseModel):
    """What the Marketplaces screen needs before any channel exists."""

    #: the channels are created (in Demo) once the company has an active warehouse to ship from
    has_active_warehouse: bool
    channel_count: int
    #: platform kind -> live credentials set in the server environment (never their values)
    live_configured: dict[str, bool]


# ---- helpers -------------------------------------------------------------------------------------------------
def _fmt(value: Decimal | None) -> str:
    return format(value.normalize(), "f") if value else "0"


def _cap(ok: bool, reason: str) -> Capability:
    return Capability(allowed=ok, reason_code=None if ok else reason)


def _live_available(kind: str) -> bool:
    return live_configured(kind)


def push_blocker(kind: str, ln: MarketplaceListing) -> str | None:
    """Why a listing's stock cannot be sent to the platform in Live mode (shown on the listing, never silent)."""
    if kind == "flipkart" and not (ln.external_id or "").strip():
        return "Add the Flipkart FSN to send stock"
    # an Amazon listing without a product type is not blocked: the first live sync reads it from Amazon
    # (getListingsItem) and keeps it; if Amazon cannot say, the push error shows on the row
    return None


def ensure_default_channels(uow: UnitOfWork) -> None:
    """The four channels exist in Demo mode, shipping from the default warehouse (first use per company)."""
    if uow.session.scalar(select(func.count()).select_from(MarketplaceChannel).where(
            MarketplaceChannel.company_id == uow.actor.company_id)):
        return
    warehouse = uow.session.scalars(
        select(Warehouse).where(Warehouse.company_id == uow.actor.company_id, Warehouse.is_active.is_(True)).order_by(Warehouse.code)
    ).first()
    if warehouse is None:
        return
    for code, name, kind in DEFAULT_CHANNELS:
        uow.add(MarketplaceChannel(id=new_id(), company_id=uow.actor.company_id, code=code, name=name, kind=kind, mode="demo",
                                   warehouse_id=warehouse.id, is_active=True))
    uow.flush()


def _channel(uow: UnitOfWork, channel_id: uuid.UUID, *, lock: bool = False) -> MarketplaceChannel:
    stmt = select(MarketplaceChannel).where(MarketplaceChannel.id == channel_id,
                                            MarketplaceChannel.company_id == uow.actor.company_id)
    row = uow.session.scalars(stmt.with_for_update() if lock else stmt).first()
    if row is None:
        raise NotFound(code="not_found", resource_type="marketplaces.channel")
    return row


def _available(uow: UnitOfWork, product_id: uuid.UUID, warehouse_id: uuid.UUID) -> Decimal:
    """Inventory available to sell (STOCK and its bins, less reservations)."""
    value = uow.session.scalar(select(StockSummary.available_on_hand).where(
        StockSummary.company_id == uow.actor.company_id, StockSummary.product_id == product_id,
        StockSummary.warehouse_id == warehouse_id))
    return Decimal(value or 0)


def _online_location(uow: UnitOfWork, warehouse_id: uuid.UUID) -> Location | None:
    return uow.session.scalars(select(Location).where(
        Location.company_id == uow.actor.company_id, Location.warehouse_id == warehouse_id,
        Location.stock_category == ONLINE, Location.is_active.is_(True)).order_by(Location.code)).first()


def _online(uow: UnitOfWork, product_id: uuid.UUID, warehouse_id: uuid.UUID) -> Decimal:
    """Company-owned stock on hand in the warehouse's ONLINE location(s)."""
    value = uow.session.scalar(
        select(func.coalesce(func.sum(StockBalance.quantity), 0)).select_from(StockBalance)
        .join(Location, Location.id == StockBalance.location_id)
        .where(StockBalance.company_id == uow.actor.company_id, StockBalance.product_id == product_id,
               StockBalance.owner_party_id.is_(None), Location.warehouse_id == warehouse_id,
               Location.stock_category == ONLINE))
    return max(Decimal(value or 0), Decimal(0))


def _stock_free(uow: UnitOfWork, product_id: uuid.UUID, warehouse_id: uuid.UUID) -> Decimal:
    """What a channel may sell of a stocked product: ONLINE on hand + inventory available in the warehouse."""
    return _online(uow, product_id, warehouse_id) + _available(uow, product_id, warehouse_id)


def _set_free(uow: UnitOfWork, parts: list[tuple[uuid.UUID, Decimal]], warehouse_id: uuid.UUID) -> Decimal:
    """How many whole sets the parts allow: the minimum over the parts of floor(free(part) / quantity per set)."""
    if not parts:
        return Decimal(0)
    whole = min((_stock_free(uow, pid, warehouse_id) / qty).to_integral_value(rounding=ROUND_FLOOR) for pid, qty in parts)
    return max(whole, Decimal(0))


def _free(uow: UnitOfWork, product_id: uuid.UUID, warehouse_id: uuid.UUID) -> Decimal:
    """What a channel may sell: for a set, what its parts allow; else ONLINE on hand + inventory available."""
    parts = catalogue.set_components(uow, [product_id]).get(product_id)
    if parts is not None:
        return _set_free(uow, parts, warehouse_id)
    return _stock_free(uow, product_id, warehouse_id)


def stock_state(free: Decimal, flag_below: Decimal, pause_below: Decimal) -> tuple[StockState, Decimal]:
    """The channel's low-stock rule: (state, quantity to push)."""
    if free < pause_below:
        return "paused_low_stock", Decimal(0)
    if free < flag_below:
        return "low_stock", free
    return "ok", free


def _channel_read(uow: UnitOfWork, ch: MarketplaceChannel) -> dict[str, Any]:
    wh_code = uow.session.scalar(select(Warehouse.code).where(Warehouse.id == ch.warehouse_id)) or ""
    listings = uow.session.scalar(select(func.count()).select_from(MarketplaceListing).where(
        MarketplaceListing.channel_id == ch.id, MarketplaceListing.is_active.is_(True))) or 0
    attention = uow.session.scalar(select(func.count()).select_from(MarketplaceOrder).where(
        MarketplaceOrder.channel_id == ch.id, MarketplaceOrder.status == "needs_attention")) or 0
    low = uow.session.scalar(select(func.count()).select_from(MarketplaceListing).where(
        MarketplaceListing.channel_id == ch.id, MarketplaceListing.is_active.is_(True),
        MarketplaceListing.stock_state.in_(("low_stock", "paused_low_stock")))) or 0
    manage, run, can_import = uow.actor.can(MANAGE), uow.actor.can(RUN), uow.actor.can(SETTLEMENT_IMPORT)
    return {
        "id": ch.id, "code": ch.code, "name": ch.name, "kind": ch.kind, "mode": ch.mode, "warehouse_id": ch.warehouse_id,
        "warehouse_code": wh_code, "is_active": ch.is_active, "live_available": _live_available(ch.kind),
        "last_synced_at": ch.last_synced_at, "last_sync_summary": ch.last_sync_summary, "listing_count": int(listings),
        "attention_count": int(attention), "low_stock_count": int(low), "flag_below": _fmt(ch.flag_below),
        "pause_below": _fmt(ch.pause_below), "version": ch.version,
        "capabilities": {
            "manage": _cap(manage, "permission_denied"),
            "sync": _cap(run and ch.is_active, "permission_denied" if not run else "inactive"),
            "simulate": _cap(run and ch.mode == "demo" and ch.is_active, "permission_denied" if not run else "live_mode"),
            "fetch_settlements": _cap(
                can_import and ch.kind == "amazon" and ch.mode == "live",
                "permission_denied" if not can_import else "not_supported" if ch.kind != "amazon" else "demo_mode",
            ),
        },
    }


def _listing_read(uow: UnitOfWork, ln: MarketplaceListing, warehouse_id: uuid.UUID, products: dict[uuid.UUID, tuple[str, str]],
                  kind: str = "") -> ListingRead:
    key, name = products.get(ln.product_id, ("", ""))
    online = _online(uow, ln.product_id, warehouse_id)
    parts = catalogue.set_components(uow, [ln.product_id]).get(ln.product_id)
    free = _set_free(uow, parts, warehouse_id) if parts is not None else online + _available(uow, ln.product_id, warehouse_id)
    return ListingRead(
        id=ln.id, channel_id=ln.channel_id, product_id=ln.product_id, product_key=key, product_name=name,
        channel_sku=ln.channel_sku, external_id=ln.external_id, product_type=ln.product_type, push_stock=ln.push_stock,
        is_active=ln.is_active, free_quantity=_fmt(free),
        online_quantity=_fmt(online), stock_state=ln.stock_state,  # type: ignore[arg-type]
        last_pushed_qty=_fmt(ln.last_pushed_qty) if ln.last_pushed_qty is not None else None,
        last_pushed_at=ln.last_pushed_at, last_push_error=ln.last_push_error, push_blocker=push_blocker(kind, ln),
        version=ln.version,
    )


def _order_read(o: MarketplaceOrder) -> OrderRead:
    return OrderRead(id=o.id, channel_id=o.channel_id, external_order_id=o.external_order_id, ordered_at=o.ordered_at,
                     status=o.status, lines=list(o.lines), attention_reason=o.attention_reason,  # type: ignore[arg-type]
                     posting_id=o.posting_id, is_demo=o.is_demo, invoice_id=o.invoice_id)


# ---- reads ---------------------------------------------------------------------------------------------------
def list_channels(uow: UnitOfWork) -> list[ChannelRead]:
    uow.actor.require(READ)
    ensure_default_channels(uow)
    rows = uow.session.scalars(select(MarketplaceChannel).where(
        MarketplaceChannel.company_id == uow.actor.company_id).order_by(MarketplaceChannel.code))
    return [ChannelRead(**_channel_read(uow, ch)) for ch in rows]


def setup(uow: UnitOfWork) -> MarketplaceSetup:
    """Whether the channels can exist yet (an active warehouse) and which platforms have live credentials."""
    uow.actor.require(READ)
    ensure_default_channels(uow)
    warehouses = uow.session.scalar(select(func.count()).select_from(Warehouse).where(
        Warehouse.company_id == uow.actor.company_id, Warehouse.is_active.is_(True))) or 0
    channels = uow.session.scalar(select(func.count()).select_from(MarketplaceChannel).where(
        MarketplaceChannel.company_id == uow.actor.company_id)) or 0
    return MarketplaceSetup(has_active_warehouse=warehouses > 0, channel_count=int(channels),
                            live_configured={kind: live_configured(kind) for _, _, kind in DEFAULT_CHANNELS})


@query(READ)
def get_channel(uow: UnitOfWork, channel_id: uuid.UUID) -> ChannelDetail:
    ch = _channel(uow, channel_id)
    listings = list(uow.session.scalars(select(MarketplaceListing).where(MarketplaceListing.channel_id == ch.id)
                                        .order_by(MarketplaceListing.channel_sku)))
    products = dict((pid, (k, n)) for pid, k, n in uow.session.execute(
        select(Product.id, Product.product_key, Product.product_name).where(Product.id.in_([ln.product_id for ln in listings]))
    )) if listings else {}
    orders = list(uow.session.scalars(select(MarketplaceOrder).where(MarketplaceOrder.channel_id == ch.id)
                                      .order_by(MarketplaceOrder.ordered_at.desc()).limit(50)))
    return ChannelDetail(
        **_channel_read(uow, ch),
        listings=[_listing_read(uow, ln, ch.warehouse_id, products, ch.kind) for ln in listings],
        orders=[_order_read(o) for o in orders],
    )


# ---- channel and listing writes ----------------------------------------------------------------------------------
def update_channel(uow: UnitOfWork, channel_id: uuid.UUID, data: ChannelUpdate) -> MarketplaceChannel:
    uow.actor.require(MANAGE)
    ch = _channel(uow, channel_id, lock=True)
    uow.expect_version(ch, data.expected_version)
    if data.mode == "live" and not _live_available(ch.kind):
        raise ValidationFailed(
            "Live mode needs the platform's credentials in the server environment",
            errors=[{"loc": ["body", "mode"], "msg": "credentials not configured", "code": "live_not_configured"}],
        )
    if data.warehouse_id is not None:
        if uow.session.scalar(select(Warehouse.id).where(Warehouse.id == data.warehouse_id,
                                                        Warehouse.company_id == uow.actor.company_id)) is None:
            raise NotFound(code="not_found", resource_type="inventory.warehouse")
        ch.warehouse_id = data.warehouse_id
    if data.mode == "live" and ch.mode != "live":
        # orders are taken from the moment the channel goes Live; earlier platform orders are not imported
        ch.last_synced_at = uow.now()
    if data.mode is not None:
        ch.mode = data.mode
    if data.is_active is not None:
        ch.is_active = data.is_active
    flag = data.flag_below if data.flag_below is not None else Decimal(ch.flag_below)
    pause = data.pause_below if data.pause_below is not None else Decimal(ch.pause_below)
    if flag < 0 or pause < 0 or pause > flag or flag > THRESHOLD_MAX:
        field = "pause_below" if data.pause_below is not None else "flag_below"
        raise ValidationFailed(
            "Pause below must be zero or more and not above Flag below",
            errors=[{"loc": ["body", field], "msg": "pause_below must be between 0 and flag_below", "code": "thresholds_invalid"}],
        )
    ch.flag_below, ch.pause_below = flag.quantize(Decimal("0.000001")), pause.quantize(Decimal("0.000001"))
    ch.updated_at = uow.now()
    uow.flush()
    uow.audit("marketplaces.channel.updated", resource_type="marketplaces.channel", resource_id=ch.id, resource_label=ch.code,
                    details=data.model_dump(mode="json", exclude={"expected_version"}, exclude_none=True))
    return ch


def create_listing(uow: UnitOfWork, channel_id: uuid.UUID, data: ListingCreate) -> MarketplaceListing:
    uow.actor.require(MANAGE)
    ch = _channel(uow, channel_id)
    if uow.session.scalar(select(Product.id).where(Product.id == data.product_id, Product.company_id == uow.actor.company_id)) is None:
        raise NotFound(code="not_found", resource_type="catalogue.product")
    if uow.session.scalar(select(MarketplaceListing.id).where(MarketplaceListing.channel_id == ch.id,
                                                             MarketplaceListing.channel_sku == data.channel_sku)):
        raise Conflict("This SKU is already mapped on the channel", code="sku_mapped")
    ln = MarketplaceListing(id=new_id(), company_id=uow.actor.company_id, channel_id=ch.id, product_id=data.product_id,
                            channel_sku=data.channel_sku, external_id=data.external_id, product_type=data.product_type,
                            push_stock=data.push_stock, is_active=True)
    uow.add(ln)
    uow.flush()
    uow.audit("marketplaces.listing.created", resource_type="marketplaces.listing", resource_id=ln.id, resource_label=ln.channel_sku)
    return ln


def update_listing(uow: UnitOfWork, listing_id: uuid.UUID, data: ListingUpdate) -> MarketplaceListing:
    uow.actor.require(MANAGE)
    ln = uow.session.scalars(select(MarketplaceListing).where(
        MarketplaceListing.id == listing_id, MarketplaceListing.company_id == uow.actor.company_id).with_for_update()).first()
    if ln is None:
        raise NotFound(code="not_found", resource_type="marketplaces.listing")
    uow.expect_version(ln, data.expected_version)
    for name, value in data.model_dump(exclude_unset=True, exclude={"expected_version"}).items():
        if name in ("push_stock", "is_active") and value is None:
            continue
        setattr(ln, name, value)
    ln.updated_at = uow.now()
    uow.flush()
    return ln


# ---- order import ------------------------------------------------------------------------------------------------
def import_order(uow: UnitOfWork, ch: MarketplaceChannel, order: ExternalOrder, *, demo: bool = False) -> MarketplaceOrder | None:
    """Store one external order once and post its stock out; returns None when it was already imported."""
    if uow.session.scalar(select(MarketplaceOrder.id).where(MarketplaceOrder.channel_id == ch.id,
                                                            MarketplaceOrder.external_order_id == order.external_order_id)):
        return None
    skus = {ln.channel_sku: ln for ln in uow.session.scalars(select(MarketplaceListing).where(
        MarketplaceListing.channel_id == ch.id, MarketplaceListing.channel_sku.in_([line.sku for line in order.lines])))}
    lines: list[dict[str, Any]] = [{"sku": line.sku, "quantity": _fmt(line.quantity), "title": line.title,
                                    "product_id": str(skus[line.sku].product_id) if line.sku in skus else None}
                                   for line in order.lines]
    row = MarketplaceOrder(id=new_id(), company_id=uow.actor.company_id, channel_id=ch.id,
                           external_order_id=order.external_order_id, ordered_at=order.ordered_at, status="needs_attention",
                           lines=lines, is_demo=demo)
    problems: list[str] = []
    sets: dict[uuid.UUID, list[tuple[uuid.UUID, Decimal]]] = {}
    wanted: dict[uuid.UUID, Decimal] = {}
    if order.status == "cancelled":
        row.status = "cancelled"
    else:
        unmapped = [line.sku for line in order.lines if line.sku not in skus]
        if unmapped:
            problems.append("SKU not mapped to a product: " + ", ".join(unmapped))
        # a set line takes its parts: the wanted quantity is aggregated per part across the order's lines
        sets = catalogue.set_components(uow, {skus[line.sku].product_id for line in order.lines if line.sku in skus})
        part_keys = dict(uow.session.execute(select(Product.id, Product.product_key).where(
            Product.id.in_({pid for parts in sets.values() for pid, _q in parts}))).all()) if sets else {}
        for line in order.lines:
            if line.sku not in skus:
                continue
            pid = skus[line.sku].product_id
            if pid not in sets:
                wanted[pid] = wanted.get(pid, Decimal(0)) + line.quantity
                if _stock_free(uow, pid, ch.warehouse_id) < wanted[pid]:
                    problems.append(f"Not enough free stock for {line.sku} in the channel warehouse")
                continue
            if not sets[pid]:
                problems.append(f"The set {line.sku} has no parts in the catalogue")
            for part, per_set in sets[pid]:
                wanted[part] = wanted.get(part, Decimal(0)) + line.quantity * per_set
                if _stock_free(uow, part, ch.warehouse_id) < wanted[part]:
                    problems.append(f"Not enough free stock for {line.sku}: part {part_keys.get(part, part)} "
                                    "in the channel warehouse")
        if not order.lines:
            problems.append("The order has no items")
    uow.add(row)
    uow.flush()
    if row.status != "cancelled" and not problems:
        source = default_location(uow, ch.warehouse_id)
        online = _online_location(uow, ch.warehouse_id)
        customer = company_location(uow, LocationType.CUSTOMER)
        stocked = set(wanted)
        units = dict(uow.session.execute(select(Product.id, func.coalesce(Product.stock_uom_code, Product.unit_of_sale, "pcs"))
                                         .where(Product.id.in_(stocked))).all())
        # ONLINE stock first, then the inventory: one posting, a line per (order line or part, source location)
        online_left = {pid: _online(uow, pid, ch.warehouse_id) if online else Decimal(0) for pid in stocked}
        posting_lines: list[PostingLine] = []

        def take(pid: uuid.UUID, quantity: Decimal) -> Decimal:
            from_online = min(online_left[pid], quantity)
            online_left[pid] -= from_online
            uom = units.get(pid) or "pcs"
            if from_online > 0 and online is not None:
                posting_lines.append(PostingLine(product_id=pid, quantity=from_online, uom_code=uom,
                                                 from_location_id=online.id, to_location_id=customer.id))
            if quantity - from_online > 0:
                posting_lines.append(PostingLine(product_id=pid, quantity=quantity - from_online, uom_code=uom,
                                                 from_location_id=source.id, to_location_id=customer.id))
            return from_online

        for line, stored in zip(order.lines, lines, strict=True):
            pid = skus[line.sku].product_id
            if pid in sets:
                stored["parts"] = [{"product_id": str(part), "quantity": _fmt(line.quantity * per_set),
                                    "from_online": _fmt(take(part, line.quantity * per_set))}
                                   for part, per_set in sets[pid]]
            else:
                stored["from_online"] = _fmt(take(pid, line.quantity))
        try:
            receipt = post_movement(uow, PostingRequest(
                source_type=SOURCE, source_id=row.id, purpose="dispatch",
                source_label=f"{ch.name} {order.external_order_id}", lines=tuple(posting_lines),
            ))
            row.posting_id = receipt.posting.id
            row.status = "posted"
            flag_modified(row, "lines")
        except AppError as exc:
            problems.append(getattr(exc, "detail", None) or str(exc))
    if problems:
        row.attention_reason = "; ".join(problems)[:2000]
    uow.flush()
    uow.emit("marketplaces.order.imported", aggregate_id=row.id, aggregate_version=None,
             payload={"channel_id": str(ch.id), "order_id": str(row.id), "status": row.status})
    return row


def simulate_order(uow: UnitOfWork, channel_id: uuid.UUID, data: SimulatedOrder) -> MarketplaceOrder:
    """Demo only: an order arrives on the channel for one listing (labelled Demo everywhere it shows)."""
    uow.actor.require(RUN)
    ch = _channel(uow, channel_id, lock=True)
    if ch.mode != "demo":
        raise Conflict("Simulated orders exist only in Demo mode", code="live_mode")
    count = uow.session.scalar(select(func.count()).select_from(MarketplaceOrder).where(MarketplaceOrder.channel_id == ch.id)) or 0
    external = f"DEMO-{ch.code.upper()}-{count + 1:05d}"
    row = import_order(uow, ch, ExternalOrder(external, uow.now(), "open", (ExternalLine(data.channel_sku, Decimal(data.quantity)),)),
                       demo=True)
    assert row is not None
    return row


# ---- sync --------------------------------------------------------------------------------------------------------
def _push_listings(uow: UnitOfWork, ch: MarketplaceChannel, adapter: Any, summary: SyncSummary, *,
                   only_changed: bool) -> None:
    """Send each push-enabled listing's quantity through the channel's low-stock rules.

    ``only_changed`` sends just the listings whose quantity differs from the last one sent (or whose last send failed):
    the quick push after a stock movement, so one order lowers every other channel at once without re-sending the
    whole catalogue."""
    for ln in uow.session.scalars(select(MarketplaceListing).where(
            MarketplaceListing.channel_id == ch.id, MarketplaceListing.push_stock.is_(True),
            MarketplaceListing.is_active.is_(True))):
        state, quantity = stock_state(_free(uow, ln.product_id, ch.warehouse_id), Decimal(ch.flag_below),
                                      Decimal(ch.pause_below))
        if ln.stock_state != state:
            # ok <-> low <-> paused: the low-stock inbox notice (ops.marketplace_low_stock) re-reads the product's listings
            uow.emit("marketplaces.listing.stock_state_changed", aggregate_id=ln.id, aggregate_version=None, payload={
                "channel_id": str(ch.id), "listing_id": str(ln.id), "product_id": str(ln.product_id),
                "channel_sku": ln.channel_sku, "from_state": ln.stock_state, "to_state": state, "quantity": _fmt(quantity)})
        ln.stock_state = state
        if only_changed and ln.last_push_error is None and ln.last_pushed_qty is not None \
                and Decimal(ln.last_pushed_qty) == quantity:
            continue
        if ch.mode == "live" and ch.kind == "amazon" and not (ln.product_type or "").strip():
            # a live Amazon push needs the product type: read it from Amazon once and keep it on the listing
            try:
                found = adapter.get_product_type(ln.channel_sku)
            except AdapterError as exc:
                ln.last_push_error = str(exc)[:500]
                summary.push_errors.append(f"{ln.channel_sku}: {exc}")
                continue
            if found:
                ln.product_type = found[:80]
                ln.updated_at = uow.now()
        try:
            adapter.push_quantity(ln.channel_sku, int(quantity), product_type=ln.product_type, external_id=ln.external_id)
            ln.last_pushed_qty, ln.last_pushed_at, ln.last_push_error = quantity, uow.now(), None
            summary.listings_pushed += 1
        except PushSkipped as exc:
            ln.last_push_error = f"Not sent: {exc}"[:500]
            summary.push_skipped.append(f"{ln.channel_sku}: {exc}")
        except AdapterError as exc:
            ln.last_push_error = str(exc)[:500]
            summary.push_errors.append(f"{ln.channel_sku}: {exc}")


def push_changed_stock(uow: UnitOfWork, channel_id: uuid.UUID, *, client: httpx.Client | None = None) -> SyncSummary:
    """The quick push (no order fetch): send the listings whose free quantity changed since they were last sent.

    Queued for each live channel when stock moves in its warehouse (``on_stock_moved``), so an order on one
    marketplace lowers the same product on every other marketplace at once instead of at their next 15-minute sync
    (meeting of 2026-12-08: "jaise hi stock kam ho raha hai, sab jagah stock kam ho")."""
    uow.actor.require(RUN)
    ch = _channel(uow, channel_id, lock=True)
    summary = SyncSummary(channel_id=ch.id, mode=ch.mode, orders_fetched=0, orders_posted=0, orders_held=0,
                          listings_pushed=0, push_errors=[])
    if not ch.is_active or ch.mode != "live":
        return summary
    try:
        _push_listings(uow, ch, adapter_for(ch.kind, ch.mode, client=client), summary, only_changed=True)
    except AdapterError as exc:
        summary.error = str(exc)
    uow.flush()
    return summary


def channels_to_push(uow: UnitOfWork, warehouse_ids: list[uuid.UUID] | None) -> list[uuid.UUID]:
    """Active live channels shipping from any of these warehouses (every live channel when the warehouses are unknown)."""
    stmt = select(MarketplaceChannel.id).where(MarketplaceChannel.company_id == uow.actor.company_id,
                                               MarketplaceChannel.mode == "live", MarketplaceChannel.is_active.is_(True))
    if warehouse_ids is not None:
        stmt = stmt.where(MarketplaceChannel.warehouse_id.in_(warehouse_ids))
    return list(uow.session.scalars(stmt.order_by(MarketplaceChannel.created_at)))


def sync_channel(uow: UnitOfWork, channel_id: uuid.UUID, *, client: httpx.Client | None = None) -> SyncSummary:
    uow.actor.require(RUN)
    ch = _channel(uow, channel_id, lock=True)
    summary = SyncSummary(channel_id=ch.id, mode=ch.mode, orders_fetched=0, orders_posted=0, orders_held=0,
                          listings_pushed=0, push_errors=[])
    if not ch.is_active:
        raise Conflict("Turn the channel on before syncing it", code="inactive")
    try:
        adapter = adapter_for(ch.kind, ch.mode, client=client)
        started = uow.now()
        for order in adapter.fetch_orders(ch.last_synced_at):
            summary.orders_fetched += 1
            row = import_order(uow, ch, order)
            if row is not None:
                summary.orders_posted += row.status == "posted"
                summary.orders_held += row.status == "needs_attention"
        _push_listings(uow, ch, adapter, summary, only_changed=False)
        ch.last_synced_at = started
    except AdapterError as exc:
        summary.error = str(exc)
    ch.last_sync_summary = summary.model_dump(mode="json")
    ch.updated_at = uow.now()
    uow.flush()
    uow.emit("marketplaces.sync.completed", aggregate_id=ch.id, aggregate_version=ch.version,
             payload={"channel_id": str(ch.id), "orders_posted": summary.orders_posted, "orders_held": summary.orders_held})
    return summary
