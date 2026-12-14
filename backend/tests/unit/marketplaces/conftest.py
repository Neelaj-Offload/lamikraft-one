"""Live marketplace adapters against a mocked HTTP transport: fake credentials, no sleeping, a fresh token cache."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from app.modules.marketplaces import adapters

AMAZON_SECRET = "amzn-client-secret-XYZ"  # noqa: S105 -- test value
AMAZON_REFRESH = "Atzr|refresh-token-ABC"
FLIPKART_SECRET = "fk-app-secret-QWE"  # noqa: S105 -- test value
Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    fake = SimpleNamespace(
        amazon_lwa_client_id="amzn1.application-oa2-client.test", amazon_lwa_client_secret=SecretStr(AMAZON_SECRET),
        amazon_refresh_token=SecretStr(AMAZON_REFRESH), amazon_seller_id="A1SELLER",
        amazon_endpoint="https://sellingpartnerapi-eu.amazon.com", amazon_marketplace_id="A21TJRUUN4KGV",
        flipkart_app_id="fk-app-id", flipkart_app_secret=SecretStr(FLIPKART_SECRET), flipkart_location_id="LOC123",
        flipkart_endpoint="https://api.flipkart.net",
    )
    monkeypatch.setattr(adapters, "get_settings", lambda: fake)
    adapters.clear_token_cache()
    yield fake
    adapters.clear_token_cache()


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waited: list[float] = []
    monkeypatch.setattr(adapters, "_sleep", waited.append)
    return waited


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    now = [1000.0]
    monkeypatch.setattr(adapters, "_clock", lambda: now[0])
    return now


def mock_client(handler: Handler, calls: list[httpx.Request]) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    return httpx.Client(transport=httpx.MockTransport(handle))
