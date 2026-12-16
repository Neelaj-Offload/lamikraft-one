"""Amazon Selling Partner API adapter against a mocked transport: token caching, searchOrders pagination and
mapping, throttling retries, the listings patch and the settlement report pull (incl. GZIP). No secret ever appears
in an error message. Runbook: docs/runbooks/marketplace-live.md
"""

from __future__ import annotations

import gzip
import json
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from app.core.config import Settings
from app.modules.marketplaces import adapters
from app.modules.marketplaces.adapters import AdapterError, PushSkipped
from app.modules.marketplaces.amazon import SETTLEMENT_REPORT_TYPE, AmazonAdapter
from tests.unit.marketplaces.conftest import AMAZON_REFRESH, AMAZON_SECRET, mock_client

EP = "https://sellingpartnerapi-eu.amazon.com"


def _token(request: httpx.Request, lifetime: int = 3600) -> httpx.Response:
    return httpx.Response(200, json={"access_token": f"Atza|tok-{lifetime}", "token_type": "bearer", "expires_in": lifetime})


def test_india_defaults_are_the_eu_endpoint_and_amazon_in() -> None:
    fields = Settings.model_fields
    assert fields["amazon_endpoint"].default == "https://sellingpartnerapi-eu.amazon.com"
    assert fields["amazon_marketplace_id"].default == "A21TJRUUN4KGV"
    assert fields["flipkart_endpoint"].default == "https://api.flipkart.net"
    for name in ("amazon_lwa_client_secret", "amazon_refresh_token", "flipkart_app_secret"):
        assert fields[name].default.get_secret_value() == ""


def test_not_configured_refuses(settings: SimpleNamespace) -> None:
    settings.amazon_seller_id = ""
    assert adapters.amazon_configured() is False and adapters.live_configured("amazon") is False
    with pytest.raises(AdapterError, match="not configured"):
        AmazonAdapter(httpx.Client())


def test_token_is_cached_for_its_lifetime(settings: SimpleNamespace, clock: list[float]) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == adapters.LWA_TOKEN_URL:
            return _token(request)
        return httpx.Response(200, json={"orders": []})

    client = mock_client(handle, calls)
    AmazonAdapter(client).fetch_orders(None)
    AmazonAdapter(client).fetch_orders(None)  # a new adapter (next sync) reuses the token
    tokens = [r for r in calls if str(r.url) == adapters.LWA_TOKEN_URL]
    assert len(tokens) == 1
    form = parse_qs(tokens[0].content.decode())
    assert form["grant_type"] == ["refresh_token"] and form["client_id"] == ["amzn1.application-oa2-client.test"]
    assert all(r.headers.get("x-amz-access-token") == "Atza|tok-3600" for r in calls if "/orders/" in str(r.url))
    clock[0] += 3600 - 59  # within a minute of expiry: sign in again
    AmazonAdapter(client).fetch_orders(None)
    assert len([r for r in calls if str(r.url) == adapters.LWA_TOKEN_URL]) == 2


def test_search_orders_pages_and_maps_cancelled_and_pending(settings: SimpleNamespace) -> None:
    calls: list[httpx.Request] = []
    page1 = {"orders": [
        {"orderId": "403-1", "createdTime": "2026-12-14T03:00:00Z", "lastUpdatedTime": "2026-12-14T03:10:00Z",
         "fulfillment": {"fulfillmentStatus": "UNSHIPPED"},
         "orderItems": [{"product": {"sellerSku": "LK-OAK-450"}, "quantityOrdered": 2},
                        {"product": {"sellerSku": "LK-ZERO"}, "quantityOrdered": 0}]},
        {"orderId": "403-2", "createdTime": "2026-12-14T03:05:00Z", "fulfillment": {"fulfillmentStatus": "PENDING"},
         "orderItems": [{"product": {"sellerSku": "LK-OAK-450"}, "quantityOrdered": 1}]},
    ], "pagination": {"nextToken": "page-2"}}
    page2 = {"orders": [
        {"orderId": "403-3", "createdTime": "2026-12-14T04:00:00Z", "fulfillment": {"fulfillmentStatus": "CANCELLED"},
         "orderItems": [{"product": {"sellerSku": "LK-MT-300"}, "quantityOrdered": 1}]},
    ]}

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == adapters.LWA_TOKEN_URL:
            return _token(request)
        assert request.url.path == "/orders/2026-01-01/orders"
        return httpx.Response(200, json=page2 if request.url.params.get("paginationToken") else page1)

    orders = AmazonAdapter(mock_client(handle, calls)).fetch_orders(None)
    assert [(o.external_order_id, o.status) for o in orders] == [("403-1", "open"), ("403-3", "cancelled")]
    assert orders[0].lines[0].sku == "LK-OAK-450" and orders[0].lines[0].quantity == Decimal(2) and len(orders[0].lines) == 1
    searches = [r for r in calls if r.url.path.startswith("/orders/")]
    assert len(searches) == 2
    first, second = searches[0].url.params, searches[1].url.params
    assert first["marketplaceIds"] == "A21TJRUUN4KGV" and first["includedData"] == "FULFILLMENT" and "lastUpdatedAfter" in first
    assert second["paginationToken"] == "page-2" and second["marketplaceIds"] == "A21TJRUUN4KGV"
    assert all("BUYER" not in r.url.params.get("includedData", "") for r in searches)  # never PII


def test_the_order_window_starts_at_least_three_minutes_back(settings: SimpleNamespace) -> None:
    """A sync right after another asked for orders since a moment ago, which Amazon refuses (400)."""
    from datetime import UTC, datetime, timedelta

    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == adapters.LWA_TOKEN_URL:
            return _token(request)
        return httpx.Response(200, json={"orders": []})

    AmazonAdapter(mock_client(handle, calls)).fetch_orders(datetime.now(UTC) - timedelta(seconds=30))
    sent = datetime.fromisoformat([r for r in calls if "/orders/" in str(r.url)][0].url.params["lastUpdatedAfter"].replace("Z", "+00:00"))
    assert datetime.now(UTC) - sent >= timedelta(minutes=3) - timedelta(seconds=2)


def test_throttling_is_retried_with_retry_after_then_bounded(settings: SimpleNamespace, sleeps: list[float]) -> None:
    calls: list[httpx.Request] = []
    throttled = [2]

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == adapters.LWA_TOKEN_URL:
            return _token(request)
        if throttled[0]:
            throttled[0] -= 1
            return httpx.Response(429, headers={"Retry-After": "3"} if throttled[0] else {}, json={"errors": [{"message": "QuotaExceeded"}]})
        return httpx.Response(200, json={"orders": []})

    assert AmazonAdapter(mock_client(handle, calls)).fetch_orders(None) == []
    assert sleeps == [3.0, 2.0]  # Retry-After first, then the 1-2-4 s backoff (second attempt)

    sleeps.clear()
    always = mock_client(lambda r: _token(r) if str(r.url) == adapters.LWA_TOKEN_URL else httpx.Response(429), [])
    with pytest.raises(AdapterError, match="limiting requests"):
        AmazonAdapter(always).fetch_orders(None)
    assert sleeps == [1.0, 2.0, 4.0]  # four attempts in all, never more


def test_expired_token_is_refreshed_once(settings: SimpleNamespace) -> None:
    calls: list[httpx.Request] = []
    rejected = [True]

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == adapters.LWA_TOKEN_URL:
            return _token(request)
        if rejected[0]:
            rejected[0] = False
            return httpx.Response(403, json={"errors": [{"code": "Unauthorized", "message": "Access token expired"}]})
        return httpx.Response(200, json={"orders": []})

    AmazonAdapter(mock_client(handle, calls)).fetch_orders(None)
    assert len([r for r in calls if str(r.url) == adapters.LWA_TOKEN_URL]) == 2


def test_push_patches_fulfillment_availability(settings: SimpleNamespace) -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == adapters.LWA_TOKEN_URL:
            return _token(request)
        if "INVALID-SKU" in request.url.path:
            return httpx.Response(200, json={"status": "INVALID", "issues": [{"code": "90220", "message": "product type mismatch"}]})
        return httpx.Response(200, json={"status": "ACCEPTED", "sku": "LK OAK/450"})

    adapter = AmazonAdapter(mock_client(handle, calls))
    adapter.push_quantity("LK OAK/450", 7, product_type="SERVING_TRAY", external_id="B0ASIN")
    patch = next(r for r in calls if r.method == "PATCH")
    assert patch.url.path == "/listings/2021-08-01/items/A1SELLER/LK%20OAK%2F450" or patch.url.raw_path.startswith(
        b"/listings/2021-08-01/items/A1SELLER/LK%20OAK%2F450")
    assert patch.url.params["marketplaceIds"] == "A21TJRUUN4KGV"
    body = json.loads(patch.content)
    assert body == {"productType": "SERVING_TRAY", "patches": [{"op": "replace", "path": "/attributes/fulfillment_availability",
                                                                 "value": [{"fulfillment_channel_code": "DEFAULT", "quantity": 7}]}]}
    with pytest.raises(PushSkipped, match="product type"):
        adapter.push_quantity("LK-X", 1, product_type=None, external_id=None)
    with pytest.raises(AdapterError, match="product type mismatch"):
        adapter.push_quantity("INVALID-SKU", 1, product_type="SERVING_TRAY", external_id=None)


def test_settlement_reports_are_listed_page_by_page_and_downloaded(settings: SimpleNamespace) -> None:
    calls: list[httpx.Request] = []
    flat = b"settlement-id\ttotal-amount\n123\t10.00\n"

    def handle(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == adapters.LWA_TOKEN_URL:
            return _token(request)
        if request.url.path == "/reports/2021-06-30/reports":
            if request.url.params.get("nextToken"):
                return httpx.Response(200, json={"reports": [
                    {"reportId": "R1", "reportType": SETTLEMENT_REPORT_TYPE, "processingStatus": "DONE",
                     "createdTime": "2026-12-01T00:00:00Z", "reportDocumentId": "DOC1"}]})
            return httpx.Response(200, json={"reports": [
                {"reportId": "R2", "reportType": SETTLEMENT_REPORT_TYPE, "processingStatus": "DONE",
                 "createdTime": "2026-12-10T00:00:00Z", "dataStartTime": "2026-11-26T00:00:00Z",
                 "dataEndTime": "2026-12-10T00:00:00Z", "reportDocumentId": "DOC2"},
                {"reportId": "R3", "reportType": SETTLEMENT_REPORT_TYPE, "processingStatus": "IN_PROGRESS", "createdTime": "2026-12-12T00:00:00Z"},
            ], "nextToken": "more"})
        if request.url.path == "/reports/2021-06-30/documents/DOC1":
            return httpx.Response(200, json={"reportDocumentId": "DOC1", "url": "https://s3.example.test/doc1"})
        if request.url.path == "/reports/2021-06-30/documents/DOC2":
            return httpx.Response(200, json={"reportDocumentId": "DOC2", "url": "https://s3.example.test/doc2", "compressionAlgorithm": "GZIP"})
        if url == "https://s3.example.test/doc1":
            assert "x-amz-access-token" not in request.headers  # the presigned link gets no token
            return httpx.Response(200, content=flat)
        if url == "https://s3.example.test/doc2":
            return httpx.Response(200, content=gzip.compress(flat))
        return httpx.Response(404)

    adapter = AmazonAdapter(mock_client(handle, calls))
    refs = adapter.list_settlement_reports()
    assert [r.report_id for r in refs] == ["R1", "R2"]  # oldest first, unfinished reports left out
    lists = [r for r in calls if r.url.path == "/reports/2021-06-30/reports"]
    assert lists[0].url.params["reportTypes"] == SETTLEMENT_REPORT_TYPE and lists[0].url.params["processingStatuses"] == "DONE"
    assert dict(lists[1].url.params) == {"nextToken": "more"}  # the token goes alone
    assert adapter.download_report("DOC1") == flat
    assert adapter.download_report("DOC2") == flat  # GZIP unzipped


def test_insecure_report_link_is_refused(settings: SimpleNamespace) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == adapters.LWA_TOKEN_URL:
            return _token(request)
        return httpx.Response(200, json={"reportDocumentId": "D", "url": "http://s3.example.test/plain"})

    with pytest.raises(AdapterError, match="secure"):
        AmazonAdapter(mock_client(handle, [])).download_report("D")


def test_errors_never_carry_secrets(settings: SimpleNamespace) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "invalid_client",
                                         "error_description": f"bad client secret {AMAZON_SECRET} for {AMAZON_REFRESH}"})

    with pytest.raises(AdapterError) as excinfo:
        AmazonAdapter(mock_client(handle, [])).fetch_orders(None)
    message = str(excinfo.value)
    assert "sign-in failed (401)" in message
    assert AMAZON_SECRET not in message and AMAZON_REFRESH not in message

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"cannot connect {request.url}")

    with pytest.raises(AdapterError) as excinfo:
        AmazonAdapter(mock_client(broken, [])).fetch_orders(None)
    assert str(excinfo.value) == "Amazon could not be reached (sign-in)"
