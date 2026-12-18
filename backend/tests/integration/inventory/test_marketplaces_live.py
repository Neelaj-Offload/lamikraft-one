"""Marketplaces ready for live credentials: Amazon settlement pull, Flipkart live sync (FSN required to push), the
setup flags (warehouse, credentials) and Live switching.

Runbook: docs/runbooks/marketplace-live.md. HTTP is mocked; credentials are test values patched into the settings.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text

from app.core.errors import Conflict, Forbidden, ServiceUnavailable, ValidationFailed
from app.modules.marketplaces import adapters
from app.modules.marketplaces import service as mk
from app.modules.marketplaces import settlements as st
from app.modules.marketplaces.amazon import SETTLEMENT_REPORT_TYPE
from app.modules.marketplaces.models import MarketplaceChannel, MarketplaceSettlement
from app.platform.uow import UnitOfWork
from app.seed.world import keys
from tests.integration.inventory.world import InvWorld

pytestmark = pytest.mark.db
SAHIL, RAVI, MEERA, ANANYA = keys.USERS.SAHIL, keys.USERS.RAVI, keys.USERS.MEERA, keys.USERS.ANANYA
FLAT_FILE = (Path(__file__).resolve().parents[2] / "fixtures" / "settlements" / "amazon_flat_file_v2.txt").read_bytes()


@pytest.fixture
def live_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    fake = SimpleNamespace(
        amazon_lwa_client_id="client", amazon_lwa_client_secret=SecretStr("amazon-secret"), amazon_refresh_token=SecretStr("refresh-token"),
        amazon_seller_id="SELLER1", amazon_endpoint="https://sp.example.test", amazon_marketplace_id="A21TJRUUN4KGV",
        flipkart_app_id="fk-app", flipkart_app_secret=SecretStr("flipkart-secret"), flipkart_location_id="LOC1",
        flipkart_endpoint="https://fk.example.test",
    )
    monkeypatch.setattr(adapters, "get_settings", lambda: fake)
    monkeypatch.setattr(adapters, "_sleep", lambda _s: None)
    adapters.clear_token_cache()
    yield fake
    adapters.clear_token_cache()


def _channel(w: InvWorld, code: str) -> mk.ChannelRead:
    with UnitOfWork(w.actor(SAHIL)) as uow:
        return next(c for c in mk.list_channels(uow) if c.code == code)


def _go_live(w: InvWorld, code: str) -> mk.ChannelRead:
    ch = _channel(w, code)
    with UnitOfWork(w.actor(SAHIL)) as uow:
        mk.update_channel(uow, ch.id, mk.ChannelUpdate(expected_version=ch.version, mode="live"))
    return _channel(w, code)


def _map(w: InvWorld, channel_id: object, sku: str, product: str, **extra: object) -> None:
    with UnitOfWork(w.actor(SAHIL)) as uow:
        mk.create_listing(uow, channel_id, mk.ListingCreate.model_validate(  # type: ignore[arg-type]
            {"product_id": str(w.ref(product)), "channel_sku": sku, **extra}))


# ---- setup flags and Live switching ---------------------------------------------------------------------------------
def test_setup_reports_credentials_and_live_switch_needs_them(inv_world: InvWorld, live_env: SimpleNamespace) -> None:
    w = inv_world
    with UnitOfWork(w.actor(MEERA)) as uow:
        setup = mk.setup(uow)
    assert setup.has_active_warehouse and setup.channel_count == 4
    assert setup.live_configured == {"amazon": True, "flipkart": True, "pepperfry": False, "website": False}
    flipkart = _channel(w, "flipkart")
    assert flipkart.live_available is True and flipkart.capabilities["fetch_settlements"].reason_code == "not_supported"
    pepperfry = _channel(w, "pepperfry")
    with pytest.raises(ValidationFailed), UnitOfWork(w.actor(SAHIL)) as uow:  # no Pepperfry adapter: never Live
        mk.update_channel(uow, pepperfry.id, mk.ChannelUpdate(expected_version=pepperfry.version, mode="live"))
    live_env.flipkart_location_id = ""  # without the location id Flipkart is not configured
    assert _channel(w, "flipkart").live_available is False
    with pytest.raises(ValidationFailed), UnitOfWork(w.actor(SAHIL)) as uow:
        mk.update_channel(uow, flipkart.id, mk.ChannelUpdate(expected_version=flipkart.version, mode="live"))
    live_env.flipkart_location_id = "LOC1"
    live = _go_live(w, "flipkart")
    assert live.mode == "live" and live.last_synced_at is not None  # orders are taken from the switch onwards
    with UnitOfWork(w.actor(SAHIL)) as uow:  # back to Demo at any time
        mk.update_channel(uow, live.id, mk.ChannelUpdate(expected_version=live.version, mode="demo"))
    assert _channel(w, "flipkart").mode == "demo"


def test_no_active_warehouse_means_no_channels_and_says_so(inv_world: InvWorld) -> None:
    w = inv_world
    with w.system() as uow:
        uow.session.execute(text("UPDATE inventory_warehouse SET is_active = false WHERE company_id = :c"), {"c": w.company_id})
    with UnitOfWork(w.actor(SAHIL)) as uow:
        assert mk.list_channels(uow) == []
        setup = mk.setup(uow)
    assert setup.has_active_warehouse is False and setup.channel_count == 0
    with w.system() as uow:
        assert uow.session.scalar(select(func.count()).select_from(MarketplaceChannel)) == 0


# ---- Flipkart live sync ---------------------------------------------------------------------------------------------
def _flipkart_client(calls: list[httpx.Request]) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/oauth-service/oauth/token":
            return httpx.Response(200, json={"access_token": "fk-token", "expires_in": 3600})
        if request.url.path == "/sellers/v3/shipments/filter/":
            body = json.loads(request.content)
            if body["filter"]["type"] == "preDispatch":
                return httpx.Response(200, json={"hasMore": False, "shipments": [{"shipmentId": "S1", "orderItems": [
                    {"orderId": "OD100", "orderItemId": "1", "sku": "FK-OAK", "quantity": 2, "status": "APPROVED",
                     "orderDate": "2026-10-12T08:00:00"}]}]})
            return httpx.Response(200, json={"hasMore": False, "shipments": []})
        if request.url.path == "/sellers/listings/v3/update/inventory":
            sku = next(iter(json.loads(request.content)))
            return httpx.Response(200, json={sku: {"status": "success", "errors": []}})
        return httpx.Response(404, json={"errors": [{"description": "unexpected"}]})

    return httpx.Client(transport=httpx.MockTransport(handle))


def test_flipkart_live_sync_posts_orders_and_skips_listings_without_fsn(inv_world: InvWorld, live_env: SimpleNamespace) -> None:
    w = inv_world
    ch = _channel(w, "flipkart")
    _map(w, ch.id, "FK-OAK", "OAK_TRAY", external_id="TRYFX9HXHZQZ8ABC")
    _map(w, ch.id, "FK-TRIVET", "MAPLE_TRIVET")  # no FSN yet
    demo = mk.get_channel(w.actor(SAHIL), ch.id)
    assert {ln.channel_sku: ln.push_blocker for ln in demo.listings} == {"FK-OAK": None, "FK-TRIVET": "Add the Flipkart FSN to send stock"}
    _go_live(w, "flipkart")
    before = w.summary("OAK_TRAY")[0]
    calls: list[httpx.Request] = []
    with UnitOfWork(w.actor(RAVI)) as uow:
        summary = mk.sync_channel(uow, ch.id, client=_flipkart_client(calls))
    assert summary.error is None and summary.orders_fetched == 1 and summary.orders_posted == 1
    assert w.summary("OAK_TRAY")[0] == before - 2
    assert summary.listings_pushed == 1 and summary.push_errors == []
    assert summary.push_skipped == ["FK-TRIVET: Add the Flipkart FSN to listing FK-TRIVET before stock is sent"]
    pushes = [json.loads(r.content) for r in calls if r.url.path == "/sellers/listings/v3/update/inventory"]
    assert pushes == [{"FK-OAK": {"product_id": "TRYFX9HXHZQZ8ABC", "locations": [{"id": "LOC1", "inventory": int(before - 2)}]}}]
    listings = {ln.channel_sku: ln for ln in mk.get_channel(w.actor(SAHIL), ch.id).listings}
    assert listings["FK-OAK"].last_push_error is None and Decimal(listings["FK-OAK"].last_pushed_qty or "0") == before - 2
    assert (listings["FK-TRIVET"].last_push_error or "").startswith("Not sent: Add the Flipkart FSN")
    assert listings["FK-TRIVET"].last_pushed_at is None
    with w.system() as uow:
        status = uow.session.execute(text("SELECT status FROM marketplaces_order WHERE external_order_id = 'OD100/1'")).scalar()
    assert status == "posted"
    with UnitOfWork(w.actor(RAVI)) as uow:  # the same order item never posts twice
        again = mk.sync_channel(uow, ch.id, client=_flipkart_client([]))
    assert again.orders_fetched == 1 and again.orders_posted == 0 and w.summary("OAK_TRAY")[0] == before - 2


# ---- Amazon settlement pull -----------------------------------------------------------------------------------------
def _amazon_client(calls: list[httpx.Request], reports: list[tuple[str, bytes]]) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        url = str(request.url)
        if url.startswith(adapters.LWA_TOKEN_URL):
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if request.url.path == "/reports/2021-06-30/reports":
            return httpx.Response(200, json={"reports": [
                {"reportId": rid, "reportType": SETTLEMENT_REPORT_TYPE, "processingStatus": "DONE",
                 "createdTime": f"2026-10-{10 + i:02d}T00:00:00Z", "reportDocumentId": f"DOC-{rid}"}
                for i, (rid, _data) in enumerate(reports)]})
        if request.url.path.startswith("/reports/2021-06-30/documents/DOC-"):
            rid = request.url.path.rsplit("DOC-", 1)[1]
            return httpx.Response(200, json={"reportDocumentId": f"DOC-{rid}", "url": f"https://s3.example.test/{rid}",
                                             "compressionAlgorithm": "GZIP"})
        if url.startswith("https://s3.example.test/"):
            rid = url.rsplit("/", 1)[1]
            return httpx.Response(200, content=gzip.compress(dict(reports)[rid]))
        return httpx.Response(404, json={"errors": [{"message": "unexpected"}]})

    return httpx.Client(transport=httpx.MockTransport(handle))


def _fetch(w: InvWorld, person: str, channel_id: object, client: httpx.Client) -> st.SettlementFetchResult:
    with UnitOfWork(w.actor(person)) as uow:
        return st.fetch_settlements(uow, channel_id, client=client)  # type: ignore[arg-type]


def test_fetch_settlements_refused_in_demo_and_for_other_platforms(inv_world: InvWorld, live_env: SimpleNamespace) -> None:
    w = inv_world
    amazon, flipkart = _channel(w, "amazon_in"), _channel(w, "flipkart")
    assert amazon.capabilities["fetch_settlements"].reason_code == "demo_mode"
    with pytest.raises(Conflict) as excinfo:
        _fetch(w, ANANYA, amazon.id, _amazon_client([], []))
    assert excinfo.value.code == "demo_mode" and "upload" in excinfo.value.detail
    with pytest.raises(Conflict) as excinfo:
        _fetch(w, ANANYA, flipkart.id, _amazon_client([], []))
    assert excinfo.value.code == "settlement_pull_unsupported"
    with pytest.raises(Forbidden):  # operations does not import settlements
        _fetch(w, RAVI, amazon.id, _amazon_client([], []))


def test_fetch_settlements_imports_each_report_once(inv_world: InvWorld, live_env: SimpleNamespace) -> None:
    w = inv_world
    ch = _go_live(w, "amazon_in")
    assert ch.capabilities["fetch_settlements"].allowed is True
    _map(w, ch.id, "LK-OAK-450", "OAK_TRAY", product_type="SERVING_TRAY")
    reports = [("R100", FLAT_FILE), ("R101", FLAT_FILE)]  # the second report carries the very same file
    calls: list[httpx.Request] = []
    first = _fetch(w, ANANYA, ch.id, _amazon_client(calls, reports))
    assert (first.imported, first.skipped, first.failed, first.more_available) == (1, 1, 0, False)
    imported = next(r for r in first.reports if r.outcome == "imported")
    assert imported.report_id == "R100" and imported.net == "1085.00" and str(imported.period_to) == "2026-10-14"
    assert next(r for r in first.reports if r.report_id == "R101").reason == "The same file was already imported"
    detail = st.get_settlement(w.actor(ANANYA), imported.settlement_id)  # type: ignore[arg-type]
    assert (detail.parser, detail.external_ref, detail.source_file_name) == ("amazon", "12345678901", "amazon-settlement-R100.txt")
    assert detail.gross == "1480.00" and detail.uploaded_by_name
    assert all("x-amz-access-token" not in r.headers for r in calls if str(r.url).startswith("https://s3.example.test/"))

    calls.clear()
    second = _fetch(w, SAHIL, ch.id, _amazon_client(calls, reports))
    assert (second.imported, second.skipped) == (0, 2)
    assert {r.report_id: r.reason for r in second.reports}["R100"] == "Already imported"
    assert not any("/documents/DOC-R100" in str(r.url) for r in calls)  # an imported report is not downloaded again
    with w.system() as uow:
        assert uow.session.scalar(select(func.count()).select_from(MarketplaceSettlement).where(
            MarketplaceSettlement.channel_id == ch.id)) == 1


def test_fetch_settlements_reports_amazon_failure_without_secrets(inv_world: InvWorld, live_env: SimpleNamespace) -> None:
    w = inv_world
    ch = _go_live(w, "amazon_in")
    failing = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(
        400, json={"error": "invalid_grant", "error_description": "refresh-token is invalid"})))
    with pytest.raises(ServiceUnavailable) as excinfo:
        _fetch(w, ANANYA, ch.id, failing)
    assert excinfo.value.code == "marketplace_unavailable" and "sign-in failed (400)" in excinfo.value.detail
    assert "refresh-token" not in excinfo.value.detail and "amazon-secret" not in excinfo.value.detail


# ---- quick push after a stock movement (meeting 2026-12-08) -----------------------------------------------------------
def test_order_on_one_channel_lowers_stock_on_every_live_channel_at_once(inv_world: InvWorld, live_env: SimpleNamespace) -> None:
    """An Amazon order lowers the Flipkart listing straight away: the stock event queues a push for each live channel
    shipping from that warehouse, and the push sends only listings whose quantity changed."""
    from app.modules.marketplaces import manifest as mk_manifest
    from app.platform.events.models import DomainEvent
    from app.platform.jobs.models import Job

    w = inv_world
    flipkart, amazon = _channel(w, "flipkart"), _channel(w, "amazon_in")
    _map(w, flipkart.id, "FK-OAK", "OAK_TRAY", external_id="TRYFX9HXHZQZ8ABC")
    _map(w, flipkart.id, "FK-TRIVET", "MAPLE_TRIVET", external_id="TRVFX9HXHZQZ8XYZ")
    _map(w, amazon.id, "LK-OAK-450", "OAK_TRAY")
    _go_live(w, "flipkart")
    with UnitOfWork(w.actor(RAVI)) as uow:  # first full sync: both Flipkart listings sent once
        first = mk.sync_channel(uow, flipkart.id, client=_flipkart_client([]))
    assert first.listings_pushed == 2
    before = w.summary("OAK_TRAY")[0]

    with UnitOfWork(w.actor(RAVI)) as uow:  # an order on Amazon (Demo) posts stock out of the same warehouse
        order = mk._order_read(mk.simulate_order(uow, amazon.id, mk.SimulatedOrder(channel_sku="LK-OAK-450", quantity=3)))
    assert order.status == "posted" and w.summary("OAK_TRAY")[0] == before - 3

    with w.system() as uow:
        event = uow.session.scalars(select(DomainEvent).where(
            DomainEvent.event_type == "inventory.stock.posted").order_by(DomainEvent.seq.desc())).first()
    assert event is not None
    with UnitOfWork(w.actor(SAHIL)) as uow:
        mk_manifest._on_stock_moved(uow, event)
        mk_manifest._on_stock_moved(uow, event)  # a retried handler queues nothing more
    with w.system() as uow:
        jobs = list(uow.session.scalars(select(Job).where(Job.kind == mk_manifest.PUSH_JOB)))
    assert [j.payload["channel_id"] for j in jobs] == [str(flipkart.id)]  # Amazon is in Demo: nothing to send

    calls: list[httpx.Request] = []
    with UnitOfWork(w.actor(RAVI)) as uow:
        pushed = mk.push_changed_stock(uow, flipkart.id, client=_flipkart_client(calls))
    assert pushed.error is None and pushed.orders_fetched == 0 and pushed.listings_pushed == 1
    bodies = [json.loads(r.content) for r in calls if r.url.path == "/sellers/listings/v3/update/inventory"]
    assert bodies == [{"FK-OAK": {"product_id": "TRYFX9HXHZQZ8ABC", "locations": [{"id": "LOC1", "inventory": int(before - 3)}]}}]

    calls.clear()  # nothing changed since: nothing is sent
    with UnitOfWork(w.actor(RAVI)) as uow:
        assert mk.push_changed_stock(uow, flipkart.id, client=_flipkart_client(calls)).listings_pushed == 0
    assert not [r for r in calls if r.url.path == "/sellers/listings/v3/update/inventory"]
