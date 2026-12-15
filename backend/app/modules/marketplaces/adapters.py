"""Marketplace adapters (module 5): what a channel can fetch (orders) and push (free quantity).

``DemoAdapter`` keeps everything inside Lamikraft One (orders arrive through "Simulate an order"; pushes are
recorded). The live adapters read their credentials from the environment only (never the database, never logged,
never returned by the API):

- ``amazon.AmazonAdapter``: Selling Partner API (Login with Amazon, Orders v2026-01-01 ``searchOrders``, Listings
  Items 2021-08-01 ``patchListingsItem``, Reports 2021-06-30 for the settlement flat file v2).
- ``flipkart.FlipkartAdapter``: Flipkart Marketplace Seller API (OAuth client credentials, shipments v3 filter,
  listings v3 inventory update).

This module holds what they share: the order shapes, the errors, a bounded retry on throttling (429/503) and an
in-process access-token cache keyed by a hash of the credentials. The HTTP client is injectable so tests run against
a mocked transport; nothing here is called in Demo mode.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

import httpx

from app.core.config import get_settings

LWA_TOKEN_URL = "https://api.amazon.com/auth/o2/token"  # noqa: S105 -- the public Login with Amazon endpoint, not a secret
#: throttling (429) and "try later" (503) are retried this many times in all, waiting Retry-After or 1, 2, 4 s
MAX_ATTEMPTS = 4
MAX_WAIT_SECONDS = 20.0
#: an access token is used until this many seconds before it expires
TOKEN_EARLY_REFRESH_SECONDS = 60
_RETRY_STATUSES = frozenset({429, 503})


@dataclass(frozen=True)
class ExternalLine:
    sku: str
    quantity: Decimal
    title: str | None = None


@dataclass(frozen=True)
class ExternalOrder:
    external_order_id: str
    ordered_at: datetime
    status: str  # "open" or "cancelled" (the platform's own state, normalised)
    lines: tuple[ExternalLine, ...] = field(default_factory=tuple)


class AdapterError(Exception):
    """A platform call failed; the message is safe to show (no secrets)."""


class PushSkipped(AdapterError):
    """The listing cannot be pushed until it is completed (FSN, product type); shown as a reason, never silent."""


class Adapter(Protocol):
    def fetch_orders(self, since: datetime | None) -> list[ExternalOrder]: ...

    def push_quantity(self, sku: str, quantity: int, *, product_type: str | None, external_id: str | None) -> None: ...

    def get_product_type(self, sku: str) -> str | None:
        """The platform's product type for the listing (Amazon needs it to push stock); None when it cannot say."""
        ...


class DemoAdapter:
    """Demo: no platform is called. Orders come from "Simulate an order"; pushes are only recorded."""

    def fetch_orders(self, since: datetime | None) -> list[ExternalOrder]:
        return []

    def push_quantity(self, sku: str, quantity: int, *, product_type: str | None, external_id: str | None) -> None:
        return None

    def get_product_type(self, sku: str) -> str | None:
        return None


# ---- configuration ---------------------------------------------------------------------------------------------
def amazon_configured() -> bool:
    s = get_settings()
    return bool(s.amazon_lwa_client_id and s.amazon_lwa_client_secret.get_secret_value()
                and s.amazon_refresh_token.get_secret_value() and s.amazon_seller_id)


def flipkart_configured() -> bool:
    s = get_settings()
    return bool(s.flipkart_app_id and s.flipkart_app_secret.get_secret_value() and s.flipkart_location_id)


def live_configured(kind: str) -> bool:
    """Whether the platform's live credentials are present in the server environment (never their values)."""
    if kind == "amazon":
        return amazon_configured()
    if kind == "flipkart":
        return flipkart_configured()
    return False


def adapter_for(kind: str, mode: str, *, client: httpx.Client | None = None) -> Adapter:
    if mode == "live" and kind == "amazon":
        from app.modules.marketplaces.amazon import AmazonAdapter

        return AmazonAdapter(client)
    if mode == "live" and kind == "flipkart":
        from app.modules.marketplaces.flipkart import FlipkartAdapter

        return FlipkartAdapter(client)
    if mode == "live":
        raise AdapterError(f"Live mode is not available for {kind} yet")
    return DemoAdapter()


# ---- shared HTTP helpers -----------------------------------------------------------------------------------------
_sleep: Callable[[float], None] = time.sleep  # tests replace it
_clock: Callable[[], float] = time.monotonic  # tests replace it


def scrub(text: str, secrets: Iterable[str]) -> str:
    """Remove any credential value from a message before it is shown or stored."""
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, "***")
    return text


def _wait_for(response: httpx.Response, attempt: int) -> float:
    raw = response.headers.get("retry-after", "").strip()
    try:
        wait = float(raw) if raw else 2.0 ** (attempt - 1)
    except ValueError:  # an HTTP date: fall back to the backoff
        wait = 2.0 ** (attempt - 1)
    return max(0.0, min(wait, MAX_WAIT_SECONDS))


def send(client: httpx.Client, method: str, url: str, *, platform: str, label: str, **kwargs: Any) -> httpx.Response:
    """One platform request with a bounded retry on 429/503 (Retry-After when given, else 1, 2, 4 s).

    Connection errors become an ``AdapterError`` whose message names only the platform and the operation."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = client.request(method, url, **kwargs)
        except httpx.TimeoutException:
            if attempt < MAX_ATTEMPTS:
                _sleep(min(2.0 ** (attempt - 1), MAX_WAIT_SECONDS))
                continue
            raise AdapterError(f"{platform} did not answer in time ({label})") from None
        except httpx.HTTPError:
            raise AdapterError(f"{platform} could not be reached ({label})") from None
        if response.status_code in _RETRY_STATUSES and attempt < MAX_ATTEMPTS:
            _sleep(_wait_for(response, attempt))
            continue
        if response.status_code == 429:
            raise AdapterError(f"{platform} is limiting requests ({label}); the next sync tries again")
        return response
    raise AssertionError("unreachable")  # pragma: no cover


@dataclass
class _Token:
    value: str
    expires_at: float


_tokens: dict[str, _Token] = {}
_tokens_lock = threading.Lock()


def token_key(platform: str, *parts: str) -> str:
    """The cache key for a credential set: a hash, so no credential is kept as a key."""
    return hashlib.sha256("\x1f".join((platform, *parts)).encode()).hexdigest()


def cached_token(key: str, fetch: Callable[[], tuple[str, int]]) -> str:
    """The cached access token for ``key``, fetched again shortly before it expires."""
    now = _clock()
    with _tokens_lock:
        hit = _tokens.get(key)
        if hit is not None and hit.expires_at > now:
            return hit.value
    value, lifetime = fetch()
    with _tokens_lock:
        _tokens[key] = _Token(value, now + max(0, int(lifetime) - TOKEN_EARLY_REFRESH_SECONDS))
    return value


def forget_token(key: str) -> None:
    with _tokens_lock:
        _tokens.pop(key, None)


def clear_token_cache() -> None:
    with _tokens_lock:
        _tokens.clear()


def error_detail(response: httpx.Response) -> str:
    """The platform's own error message (Amazon ``errors[0].message``, Flipkart ``errors[0].description``)."""
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    errors = body.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        first = errors[0]
        return str(first.get("message") or first.get("description") or first.get("code") or "")[:300]
    return str(body.get("error_description") or body.get("error") or body.get("message") or "")[:300]
