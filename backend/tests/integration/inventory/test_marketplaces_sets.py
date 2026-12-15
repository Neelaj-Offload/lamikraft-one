"""Sets built from their parts, and the Amazon product type read before a live push.

A set's free quantity is what its parts allow; a set order posts its parts (ONLINE first per part) in one posting; a
short part holds the order naming the set SKU and the part. ``replace_set_components`` keeps sets one level deep.

Spec: docs/superpowers/specs/2026-12-14-marketplace-catalogue-go-live-design.md (1, 2)
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from decimal import ROUND_FLOOR, Decimal
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text

from app.core.errors import Conflict, Forbidden, ValidationFailed
from app.modules.catalogue import service as catalogue
from app.modules.catalogue.schemas import ProductCreate, ProductUpdate
from app.modules.inventory import documents
from app.modules.inventory import service as inventory
from app.modules.inventory.models import Location, StockBalance
from app.modules.inventory.schemas import RelocationCreate
from app.modules.marketplaces import adapters
from app.modules.marketplaces import service as mk
from app.platform.uow import UnitOfWork
from app.seed.world import keys
from tests.integration.inventory.world import InvWorld, assert_ledger_consistent

pytestmark = pytest.mark.db
SAHIL, RAVI, MEERA, PRIYA = keys.USERS.SAHIL, keys.USERS.RAVI, keys.USERS.MEERA, keys.USERS.PRIYA
#: SeedContext.refs keys of the seeded products (the attribute names of keys.PRODUCTS)
OAK, TRIVET, ASH = "OAK_TRAY", "MAPLE_TRIVET", "ASH_BOARD"


# ---- helpers --------------------------------------------------------------------------------------------------------
def _new_set(w: InvWorld, key: str, parts: list[tuple[str, str]]) -> uuid.UUID:
    with UnitOfWork(w.actor(PRIYA)) as uow:
        created = catalogue.create_product(uow, ProductCreate(
            product_key=key, product_name=f"Set {key}", category_id=w.ref(keys.CATEGORIES.SERVEWARE), unit_of_sale="pcs",
            item_class="set", is_stock_tracked=True))
        set_id = created.product.id
        catalogue.replace_set_components(uow, set_id, [(w.ref(p), Decimal(q)) for p, q in parts])
    return set_id


def _channel(w: InvWorld, code: str) -> mk.ChannelRead:
    with UnitOfWork(w.actor(SAHIL)) as uow:
        return next(c for c in mk.list_channels(uow) if c.code == code)


def _map(w: InvWorld, channel_id: uuid.UUID, sku: str, product_id: uuid.UUID, **extra: object) -> None:
    with UnitOfWork(w.actor(SAHIL)) as uow:
        mk.create_listing(uow, channel_id, mk.ListingCreate.model_validate(
            {"product_id": str(product_id), "channel_sku": sku, **extra}))


def _listing(w: InvWorld, channel_id: uuid.UUID, sku: str) -> mk.ListingRead:
    return next(ln for ln in mk.get_channel(w.actor(SAHIL), channel_id).listings if ln.channel_sku == sku)


def _location(w: InvWorld, code: str) -> Location:
    with w.system() as uow:
        loc = uow.session.scalars(select(Location).where(Location.warehouse_id == w.warehouse_id, Location.code == code)).one()
        uow.session.expunge(loc)
        return loc


def _on_hand(w: InvWorld, product: str, code: str) -> Decimal:
    loc = _location(w, code)
    with w.system() as uow:
        value = uow.session.scalar(select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(
            StockBalance.location_id == loc.id, StockBalance.product_id == w.ref(product)))
    return Decimal(value)


def _to_online(w: InvWorld, product: str, qty: int) -> None:
    with w.system() as uow:
        stock = inventory.default_location(uow, w.warehouse_id).id
    online = _location(w, "ONLINE").id
    with w.uow(RAVI) as uow:
        documents.relocate(uow, RelocationCreate(product_id=w.ref(product), from_location_id=stock, to_location_id=online,
                                                 quantity=Decimal(qty), unit="pcs"))


def _free(w: InvWorld, product: str) -> Decimal:
    with w.system() as uow:
        return mk._free(uow, w.ref(product), w.warehouse_id)


# ---- the catalogue ------------------------------------------------------------------------------------------------
def test_a_set_shows_its_parts_and_is_never_stock_tracked(inv_world: InvWorld) -> None:
    w = inv_world
    set_id = _new_set(w, "TST-SET-OT2-MT1", [(OAK, "2"), (TRIVET, "1")])
    detail = catalogue.get_product(w.actor(MEERA), set_id)
    assert detail.item_class == "set" and detail.stock_attributes.is_stock_tracked is False
    assert [(c.product_key, str(c.quantity)) for c in detail.components] == [
        (keys.PRODUCTS.MAPLE_TRIVET, "1"), (keys.PRODUCTS.OAK_TRAY, "2")]
    assert catalogue.get_product(w.actor(MEERA), w.ref(OAK)).components == []
    with w.system() as uow:
        assert catalogue.set_components(uow, [set_id, w.ref(OAK)]) == {
            set_id: [(w.ref(TRIVET), Decimal(1)), (w.ref(OAK), Decimal(2))]}
        audits = uow.session.execute(text(
            "SELECT count(*) FROM audit_log WHERE action = 'catalogue.product.set_components_replaced' "
            "AND resource_id = :id"), {"id": set_id}).scalar()
    assert audits == 1


def test_replace_set_components_keeps_sets_one_level(inv_world: InvWorld) -> None:
    w = inv_world
    inner = _new_set(w, "TST-SET-INNER", [(OAK, "1")])
    outer = _new_set(w, "TST-SET-OUTER", [(TRIVET, "1")])
    with pytest.raises(ValidationFailed) as excinfo, UnitOfWork(w.actor(PRIYA)) as uow:
        catalogue.replace_set_components(uow, outer, [(w.ref(TRIVET), Decimal(1)), (inner, Decimal(1))])
    assert [(e["loc"], e["code"]) for e in excinfo.value.extra["errors"]] == [(["body", "parts", 1], "part_is_a_set")]
    with pytest.raises(ValidationFailed) as excinfo, UnitOfWork(w.actor(PRIYA)) as uow:
        catalogue.replace_set_components(uow, outer, [(w.ref(OAK), Decimal(0)), (outer, Decimal(1)),
                                                      (w.ref(TRIVET), Decimal(1)), (w.ref(TRIVET), Decimal(2))])
    assert [e["code"] for e in excinfo.value.extra["errors"]] == ["quantity_not_positive", "part_is_the_set", "duplicate_part"]
    with pytest.raises(Conflict) as conflict, UnitOfWork(w.actor(PRIYA)) as uow:  # only a set has parts
        catalogue.replace_set_components(uow, w.ref(ASH), [(w.ref(OAK), Decimal(1))])
    assert conflict.value.code == "not_a_set"
    with pytest.raises(Forbidden), UnitOfWork(w.actor(MEERA)) as uow:  # sales reads the catalogue, does not edit it
        catalogue.replace_set_components(uow, outer, [(w.ref(OAK), Decimal(1))])
    with UnitOfWork(w.actor(PRIYA)) as uow:  # the same parts again change nothing
        assert catalogue.replace_set_components(uow, outer, [(w.ref(TRIVET), Decimal(1))]) is False
        assert catalogue.replace_set_components(uow, outer, [(w.ref(TRIVET), Decimal(3))]) is True
    with pytest.raises(Conflict) as conflict, UnitOfWork(w.actor(PRIYA)) as uow:  # a part cannot become a set
        version = catalogue.get_product(uow, w.ref(TRIVET)).version
        catalogue.update_product(uow, w.ref(TRIVET), ProductUpdate(expected_version=version, item_class="set"))
    assert conflict.value.code == "product_is_a_part"


# ---- free quantity and orders ---------------------------------------------------------------------------------------
def test_set_free_quantity_is_what_its_parts_allow(inv_world: InvWorld) -> None:
    w = inv_world
    set_id = _new_set(w, "TST-SET-OT2-MT1", [(OAK, "2"), (TRIVET, "1")])
    empty = _new_set(w, "TST-SET-EMPTY", [])
    _to_online(w, OAK, 3)  # ONLINE stock counts towards the parts' free quantity
    expected = min((_free(w, OAK) / 2).to_integral_value(rounding=ROUND_FLOOR), _free(w, TRIVET))
    assert expected > 0
    with w.system() as uow:
        assert mk._free(uow, set_id, w.warehouse_id) == expected
        assert mk._free(uow, empty, w.warehouse_id) == 0
    ch = _channel(w, "pepperfry")
    _map(w, ch.id, "PF-SET", set_id)
    _map(w, ch.id, "PF-EMPTY", empty)
    assert Decimal(_listing(w, ch.id, "PF-SET").free_quantity) == expected
    with UnitOfWork(w.actor(RAVI)) as uow:
        mk.sync_channel(uow, ch.id)
    assert Decimal(_listing(w, ch.id, "PF-SET").last_pushed_qty or "-1") == expected
    empty_listing = _listing(w, ch.id, "PF-EMPTY")
    assert Decimal(empty_listing.last_pushed_qty or "-1") == 0 and empty_listing.stock_state == "paused_low_stock"


def test_a_set_order_posts_its_parts_online_first(inv_world: InvWorld) -> None:
    w = inv_world
    set_id = _new_set(w, "TST-SET-OT2-MT1", [(OAK, "2"), (TRIVET, "1")])
    ch = _channel(w, "amazon_in")
    _map(w, ch.id, "AMZ-SET", set_id)
    _to_online(w, OAK, 4)
    oak_available, trivet_available = w.summary(OAK)[0], w.summary(TRIVET)[0]
    with UnitOfWork(w.actor(RAVI)) as uow:
        order = mk._order_read(mk.simulate_order(uow, ch.id, mk.SimulatedOrder(channel_sku="AMZ-SET", quantity=3)))
    assert order.status == "posted" and order.attention_reason is None
    line = order.lines[0]
    assert (line["sku"], line["quantity"], line["product_id"]) == ("AMZ-SET", "3", str(set_id))
    assert line["parts"] == [  # by part key: the trivet, then the tray
        {"product_id": str(w.ref(TRIVET)), "quantity": "3", "from_online": "0"},
        {"product_id": str(w.ref(OAK)), "quantity": "6", "from_online": "4"},
    ]
    assert _on_hand(w, OAK, "ONLINE") == 0  # the 4 online trays went first
    assert w.summary(OAK)[0] == oak_available - 2 and w.summary(TRIVET)[0] == trivet_available - 3
    with w.system() as uow:
        moves = uow.session.execute(text(
            "SELECT count(*) FROM inventory_stock_movement m WHERE m.posting_id = :pid"), {"pid": order.posting_id}).scalar()
        postings = uow.session.execute(text(
            "SELECT count(*) FROM inventory_stock_posting WHERE source_type = 'marketplace_order' AND source_id = :id"),
            {"id": order.id}).scalar()
    assert (moves, postings) == (3, 1)
    assert_ledger_consistent(w)


def test_a_set_order_with_a_short_part_is_held(inv_world: InvWorld) -> None:
    w = inv_world
    too_many = int(_free(w, TRIVET)) + 1
    set_id = _new_set(w, "TST-SET-BIG", [(OAK, "1"), (TRIVET, str(too_many))])
    ch = _channel(w, "flipkart")
    _map(w, ch.id, "FK-SET", set_id)
    assert Decimal(_listing(w, ch.id, "FK-SET").free_quantity) == 0
    oak_available, trivet_available = w.summary(OAK)[0], w.summary(TRIVET)[0]
    with UnitOfWork(w.actor(RAVI)) as uow:
        held = mk._order_read(mk.simulate_order(uow, ch.id, mk.SimulatedOrder(channel_sku="FK-SET", quantity=1)))
    assert held.status == "needs_attention" and held.posting_id is None
    assert held.attention_reason == f"Not enough free stock for FK-SET: part {keys.PRODUCTS.MAPLE_TRIVET} in the channel warehouse"
    assert (w.summary(OAK)[0], w.summary(TRIVET)[0]) == (oak_available, trivet_available)


# ---- Amazon product type before a live push -------------------------------------------------------------------------
@pytest.fixture
def live_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    fake = SimpleNamespace(
        amazon_lwa_client_id="client", amazon_lwa_client_secret=SecretStr("amazon-secret"),
        amazon_refresh_token=SecretStr("refresh-token"), amazon_seller_id="SELLER1", amazon_endpoint="https://sp.example.test",
        amazon_marketplace_id="A21TJRUUN4KGV", flipkart_app_id="", flipkart_app_secret=SecretStr(""),
        flipkart_location_id="", flipkart_endpoint="https://fk.example.test",
    )
    monkeypatch.setattr(adapters, "get_settings", lambda: fake)
    monkeypatch.setattr(adapters, "_sleep", lambda _s: None)
    adapters.clear_token_cache()
    yield fake
    adapters.clear_token_cache()


def _amazon(calls: list[httpx.Request]) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        path = request.url.path
        if str(request.url).startswith(adapters.LWA_TOKEN_URL):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if path == "/orders/2026-01-01/orders":
            return httpx.Response(200, json={"orders": []})
        if request.method == "GET" and path == "/listings/2021-08-01/items/SELLER1/AMZ-OAK":
            return httpx.Response(200, json={"sku": "AMZ-OAK", "summaries": [
                {"marketplaceId": "A21TJRUUN4KGV", "asin": "B0TEST", "productType": "SERVING_TRAY"}]})
        if request.method == "GET" and path == "/listings/2021-08-01/items/SELLER1/AMZ-GONE":
            return httpx.Response(404, json={"errors": [{"code": "NOT_FOUND", "message": "SKU not found"}]})
        if request.method == "PATCH":
            return httpx.Response(200, json={"sku": path.rsplit("/", 1)[1], "status": "ACCEPTED"})
        return httpx.Response(404, json={"errors": [{"message": "unexpected"}]})

    return httpx.Client(transport=httpx.MockTransport(handle))


def test_live_amazon_sync_reads_and_stores_the_product_type(inv_world: InvWorld, live_env: SimpleNamespace) -> None:
    w = inv_world
    ch = _channel(w, "amazon_in")
    _map(w, ch.id, "AMZ-OAK", w.ref(OAK))
    _map(w, ch.id, "AMZ-GONE", w.ref(TRIVET))
    with UnitOfWork(w.actor(SAHIL)) as uow:
        mk.update_channel(uow, ch.id, mk.ChannelUpdate(expected_version=ch.version, mode="live"))
    calls: list[httpx.Request] = []
    with UnitOfWork(w.actor(RAVI)) as uow:
        summary = mk.sync_channel(uow, ch.id, client=_amazon(calls))
    assert summary.error is None and summary.push_errors == [] and summary.listings_pushed == 1
    assert summary.push_skipped == ["AMZ-GONE: Set the Amazon product type on listing AMZ-GONE before stock is sent"]
    lookup = next(r for r in calls if r.method == "GET" and r.url.path.endswith("/AMZ-OAK"))
    assert (lookup.url.params["marketplaceIds"], lookup.url.params["includedData"]) == ("A21TJRUUN4KGV", "summaries")
    patch = next(r for r in calls if r.method == "PATCH")
    assert json.loads(patch.content)["productType"] == "SERVING_TRAY"
    listings = {ln.channel_sku: ln for ln in mk.get_channel(w.actor(SAHIL), ch.id).listings}
    assert listings["AMZ-OAK"].product_type == "SERVING_TRAY" and listings["AMZ-OAK"].push_blocker is None
    assert listings["AMZ-GONE"].product_type is None and (listings["AMZ-GONE"].last_push_error or "").startswith("Not sent:")

    calls.clear()
    with UnitOfWork(w.actor(RAVI)) as uow:  # the stored type is used: Amazon is not asked again
        mk.sync_channel(uow, ch.id, client=_amazon(calls))
    assert not any(r.method == "GET" and r.url.path.endswith("/AMZ-OAK") for r in calls)
