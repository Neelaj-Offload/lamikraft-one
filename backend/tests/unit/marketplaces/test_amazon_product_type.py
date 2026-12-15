"""Amazon ``getListingsItem`` (``includedData=summaries``) read for the listing's product type, against a mocked
transport: the marketplace's summary wins, an unknown SKU or a missing type is None, other failures raise."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.modules.marketplaces import adapters
from app.modules.marketplaces.adapters import AdapterError, DemoAdapter
from app.modules.marketplaces.amazon import AmazonAdapter
from tests.unit.marketplaces.conftest import AMAZON_REFRESH, AMAZON_SECRET, mock_client


def _client(calls: list[httpx.Request], status: int, body: dict[str, object]) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        if str(request.url) == adapters.LWA_TOKEN_URL:
            return httpx.Response(200, json={"access_token": "Atza|tok", "expires_in": 3600})
        return httpx.Response(status, json=body)

    return mock_client(handle, calls)


def test_product_type_is_read_from_the_marketplace_summary(settings: SimpleNamespace) -> None:
    calls: list[httpx.Request] = []
    body = {"sku": "LAMI CB02/4", "summaries": [
        {"marketplaceId": "ATVPDKIKX0DER", "productType": "OTHER_TYPE"},
        {"marketplaceId": "A21TJRUUN4KGV", "asin": "B0TEST", "productType": "CUTTING_BOARD"},
    ]}
    assert AmazonAdapter(_client(calls, 200, body)).get_product_type("LAMI CB02/4") == "CUTTING_BOARD"
    get = next(r for r in calls if r.method == "GET")
    assert get.url.raw_path.startswith(b"/listings/2021-08-01/items/A1SELLER/LAMI%20CB02%2F4")
    assert (get.url.params["marketplaceIds"], get.url.params["includedData"]) == ("A21TJRUUN4KGV", "summaries")
    assert get.headers["x-amz-access-token"] == "Atza|tok"


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, {"sku": "X", "summaries": []}),
        (200, {"sku": "X", "summaries": [{"marketplaceId": "A21TJRUUN4KGV", "productType": "  "}]}),
        (200, {"sku": "X"}),
        (404, {"errors": [{"code": "NOT_FOUND", "message": "SKU X not found"}]}),
    ],
)
def test_no_product_type_is_none(settings: SimpleNamespace, status: int, body: dict[str, object]) -> None:
    assert AmazonAdapter(_client([], status, body)).get_product_type("X") is None


def test_other_failures_raise_without_secrets(settings: SimpleNamespace) -> None:
    body = {"errors": [{"message": f"denied for {AMAZON_SECRET} {AMAZON_REFRESH}"}]}
    with pytest.raises(AdapterError) as excinfo:
        AmazonAdapter(_client([], 400, body)).get_product_type("X")
    message = str(excinfo.value)
    assert "(400)" in message and AMAZON_SECRET not in message and AMAZON_REFRESH not in message


def test_demo_adapter_has_no_product_type() -> None:
    assert DemoAdapter().get_product_type("X") is None
