"""Flipkart Seller API adapter against a mocked transport: client-credentials token (cached), shipments v3 search
with next pages, order-item mapping incl. cancellations, the inventory payload, throttling and secret-free errors.
Unverified details are listed at the top of app/modules/marketplaces/flipkart.py.
"""

from __future__ import annotations

import base64
import json
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from app.modules.marketplaces import adapters
from app.modules.marketplaces.adapters import AdapterError, PushSkipped
from app.modules.marketplaces.flipkart import FlipkartAdapter
from tests.unit.marketplaces.conftest import FLIPKART_SECRET, mock_client

HOST = "https://api.flipkart.net"
TOKEN_PATH = "/oauth-service/oauth/token"


def _token() -> httpx.Response:
    return httpx.Response(200, json={"access_token": "fk-token", "token_type": "bearer", "expires_in": 3600, "scope": "Seller_Api"})


def _item(order: str, item: str, sku: str, qty: int, status: str = "APPROVED", date: str = "2026-12-14T10:15:00") -> dict[str, object]:
    return {"orderId": order, "orderItemId": item, "sku": sku, "fsn": "FSN" + sku, "quantity": qty, "status": status,
            "orderDate": date, "priceComponents": {"sellingPrice": 499.0}}


def test_configured_needs_id_secret_and_location(settings: SimpleNamespace) -> None:
    assert adapters.flipkart_configured() and adapters.live_configured("flipkart")
    settings.flipkart_location_id = ""
    assert not adapters.flipkart_configured()
    with pytest.raises(AdapterError, match="not configured"):
        FlipkartAdapter(httpx.Client())
    assert adapters.live_configured("pepperfry") is False


def test_token_uses_basic_auth_and_is_cached(settings: SimpleNamespace, clock: list[float]) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return _token()
        return httpx.Response(200, json={"hasMore": False, "shipments": []})

    client = mock_client(handle, calls)
    FlipkartAdapter(client).fetch_orders(None)
    FlipkartAdapter(client).fetch_orders(None)
    tokens = [r for r in calls if r.url.path == TOKEN_PATH]
    assert len(tokens) == 1 and tokens[0].method == "GET"
    assert dict(tokens[0].url.params) == {"grant_type": "client_credentials", "scope": "Seller_Api"}
    assert tokens[0].headers["authorization"] == "Basic " + base64.b64encode(f"fk-app-id:{FLIPKART_SECRET}".encode()).decode()
    assert all(r.headers["authorization"] == "Bearer fk-token" for r in calls if r.url.path != TOKEN_PATH)


def test_sandbox_endpoint_is_selectable(settings: SimpleNamespace) -> None:
    settings.flipkart_endpoint = "https://sandbox-api.flipkart.net/"
    calls: list[httpx.Request] = []
    client = mock_client(lambda r: _token() if r.url.path == TOKEN_PATH else httpx.Response(200, json={"hasMore": False}), calls)
    FlipkartAdapter(client).fetch_orders(None)
    assert {r.url.host for r in calls} == {"sandbox-api.flipkart.net"}
    settings.flipkart_endpoint = "http://api.flipkart.net"
    with pytest.raises(AdapterError, match="https"):
        FlipkartAdapter(client)


def test_shipments_search_pages_and_maps_items(settings: SimpleNamespace) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return _token()
        if request.method == "GET":  # the next page, followed as given
            assert request.url.path == "/sellers/v3/shipments/filter" and request.url.params["next_token"] == "abc"
            return httpx.Response(200, json={"hasMore": False, "shipments": [
                {"shipmentId": "S2", "orderItems": [_item("OD2", "I2", "LK-MT-300", 1, "PACKED", "2026-12-14T11:00:00+05:30")]}]})
        body = json.loads(request.content)
        kind = body["filter"]["type"]
        if kind == "preDispatch":
            return httpx.Response(200, json={"hasMore": True, "nextPageUrl": "/v3/shipments/filter?next_token=abc", "shipments": [
                {"shipmentId": "S1", "orderItems": [_item("OD1", "I1", "LK-OAK-450", 2), _item("OD1", "I1b", "LK-OAK-450", 1, "CANCELLED")]}]})
        if kind == "cancelled" and body["filter"]["cancellationType"] == "buyerCancellation":
            return httpx.Response(200, json={"hasMore": False, "shipments": [
                {"shipmentId": "S3", "orderItems": [_item("OD3", "I3", "LK-OAK-450", 1, "CANCELLED")]}]})
        return httpx.Response(200, json={"hasMore": False, "shipments": []})

    orders = {o.external_order_id: o for o in FlipkartAdapter(mock_client(handle, calls)).fetch_orders(None)}
    assert set(orders) == {"OD1/I1", "OD1/I1b", "OD2/I2", "OD3/I3"}
    assert orders["OD1/I1"].status == "open" and orders["OD1/I1"].lines[0].quantity == Decimal(2)
    assert orders["OD1/I1"].lines[0].sku == "LK-OAK-450"
    assert orders["OD1/I1b"].status == "cancelled" and orders["OD3/I3"].status == "cancelled"
    assert orders["OD1/I1"].ordered_at.utcoffset().total_seconds() == 5.5 * 3600  # a date without a zone is IST
    posts = [json.loads(r.content) for r in calls if r.method == "POST"]
    assert all(r.url.path == "/sellers/v3/shipments/filter/" for r in calls if r.method == "POST")
    kinds = [(p["filter"]["type"], p["filter"].get("shipmentTypes"), p["filter"].get("cancellationType")) for p in posts]
    assert kinds == [("preDispatch", None, None), ("postDispatch", ["NORMAL"], None), ("postDispatch", ["SELF"], None),
                     ("cancelled", None, "marketplaceCancellation"), ("cancelled", None, "sellerCancellation"),
                     ("cancelled", None, "buyerCancellation")]
    assert posts[0]["filter"]["states"] == ["APPROVED", "PACKING_IN_PROGRESS", "PACKED", "FORM_FAILED", "READY_TO_DISPATCH"]
    assert set(posts[0]["filter"]["orderDate"]) == {"from", "to"} and posts[0]["pagination"] == {"pageSize": 20}
    assert set(posts[3]["filter"]["cancellationDate"]) == {"from", "to"}


def test_next_page_on_another_host_is_refused(settings: SimpleNamespace) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return _token()
        return httpx.Response(200, json={"hasMore": True, "nextPageUrl": "https://evil.example.test/v3/shipments/filter?x=1", "shipments": []})

    with pytest.raises(AdapterError, match="another host"):
        FlipkartAdapter(mock_client(handle, [])).fetch_orders(None)


def test_inventory_update_payload_and_results(settings: SimpleNamespace) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return _token()
        sku = next(iter(json.loads(request.content)))
        if sku == "LK-BAD":
            return httpx.Response(200, json={sku: {"status": "failure", "errors": [{"severity": "ERROR", "code": 1007, "description": "Invalid product_id"}],
                                                   "attribute_errors": []}})
        if sku == "LK-WARN":
            return httpx.Response(200, json={sku: {"status": "warning", "errors": [], "attribute_errors": []}})
        return httpx.Response(200, json={sku: {"status": "success", "errors": [], "attribute_errors": []}})

    adapter = FlipkartAdapter(mock_client(handle, calls))
    adapter.push_quantity("LK-OAK-450", 12, product_type=None, external_id="TRYFX9HXHZQZ8ABC")
    post = next(r for r in calls if r.method == "POST")
    assert post.url.path == "/sellers/listings/v3/update/inventory"
    assert json.loads(post.content) == {"LK-OAK-450": {"product_id": "TRYFX9HXHZQZ8ABC", "locations": [{"id": "LOC123", "inventory": 12}]}}
    adapter.push_quantity("LK-WARN", 0, product_type=None, external_id="FSN0000000000W")
    with pytest.raises(AdapterError, match="Invalid product_id"):
        adapter.push_quantity("LK-BAD", 3, product_type=None, external_id="FSN0000000000B")
    with pytest.raises(PushSkipped, match="FSN"):
        adapter.push_quantity("LK-NOFSN", 3, product_type=None, external_id="  ")
    assert len([r for r in calls if r.method == "POST"]) == 3  # the listing without FSN never reached Flipkart


def test_throttling_retried_then_bounded(settings: SimpleNamespace, sleeps: list[float]) -> None:
    left = [1]

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return _token()
        if left[0]:
            left[0] -= 1
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"LK-1": {"status": "success"}})

    FlipkartAdapter(mock_client(handle, [])).push_quantity("LK-1", 1, product_type=None, external_id="FSN00000000001")
    assert sleeps == [1.0]
    sleeps.clear()
    always = mock_client(lambda r: _token() if r.url.path == TOKEN_PATH else httpx.Response(503), [])
    with pytest.raises(AdapterError, match=r"failed \(503\)"):
        FlipkartAdapter(always).push_quantity("LK-1", 1, product_type=None, external_id="FSN00000000001")
    assert sleeps == [1.0, 2.0, 4.0]


def test_errors_never_carry_the_secret(settings: SimpleNamespace) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "unauthorized", "error_description": f"Bad credentials fk-app-id:{FLIPKART_SECRET}"})

    with pytest.raises(AdapterError) as excinfo:
        FlipkartAdapter(mock_client(handle, [])).fetch_orders(None)
    assert "Flipkart sign-in failed (401)" in str(excinfo.value) and FLIPKART_SECRET not in str(excinfo.value)
