"""Flipkart Marketplace Seller API adapter (orders from shipments v3, stock through listings v3).

Verified against Flipkart's seller API documentation on 2026-12-14:

- Token: ``GET {host}/oauth-service/oauth/token?grant_type=client_credentials&scope=Seller_Api`` with HTTP Basic
  ``app id:app secret``; production host ``https://api.flipkart.net``.
  -- https://seller.flipkart.com/api-docs/FMSAPI.html
- Orders: ``POST {host}/sellers/v3/shipments/filter/`` with ``{"filter": {"type", "states", "orderDate" |
  "cancellationDate": {"from", "to"}, ...}, "pagination": {"pageSize": 1-20}, "sort": {...}}``. Types and states:
  ``preDispatch`` (APPROVED, PACKING_IN_PROGRESS, PACKED, FORM_FAILED, READY_TO_DISPATCH), ``postDispatch``
  (SHIPPED, DELIVERED, PICKUP_COMPLETE; SELF and NORMAL shipments asked separately), ``cancelled`` (needs
  ``cancellationType``: marketplaceCancellation, sellerCancellation, buyerCancellation). Dates without a time zone are
  read as IST. The answer has ``hasMore``, ``nextPageUrl`` and ``shipments[].orderItems[]`` with ``orderItemId``,
  ``orderId``, ``sku``, ``fsn``, ``quantity``, ``status`` (CANCELLED among them), ``orderDate``. At most 5000 results
  per search. Next pages: the ``nextPageUrl`` as given, through ``GET /v3/shipments/filter``.
  -- https://seller.flipkart.com/api-docs/order-api-docs/OMAPIRef.html,
     https://flipkart.github.io/fk-api-platform-docs/docs/mp-api_versioned/shipment-v-3
- Stock: ``POST {host}/sellers/listings/v3/update/inventory`` with ``{"<sku>": {"product_id": "<FSN>", "locations":
  [{"id": "<location id>", "inventory": n}]}}`` (at most 10 SKUs); the answer is keyed by SKU with ``status``
  success / failure / warning and ``errors[].description``.
  -- https://seller.flipkart.com/api-docs/listing-api-docs/LMAPIRef.html
- Settlements: the Reports API (``settled_transaction_ledger``) is a paid service offered only through third-party
  partner tokens, so settlements stay an upload (Settlements tab) for Flipkart.
  -- https://seller.flipkart.com/api-docs/reports-api-docs/RMAPIOverview.html

UNVERIFIED ASSUMPTIONS (check with the first sandbox or production call):

1. The sandbox host is ``https://sandbox-api.flipkart.net`` with the same paths (not in the pages above; set it with
   ``LK_FLIPKART_ENDPOINT``).
2. The token answer is ``{"access_token", "expires_in"}`` (standard OAuth; the page shows only the request).
3. ``nextPageUrl`` is a path relative to ``{host}/sellers`` (e.g. ``/v3/shipments/filter?...``), or a full URL on
   the same host; anything on another host is refused so the token never leaves Flipkart.
4. ``filter.type`` for cancellations is spelt ``cancelled`` and its state ``CANCELLED`` (the page uses both
   ``Cancelled`` and ``CANCELLED``).
5. ``sort.field = orderDate`` is accepted for preDispatch and postDispatch searches.
6. A ``warning`` status on an inventory update means the quantity was taken.
7. The location id in ``LK_FLIPKART_LOCATION_ID`` is the seller's dispatch location id from Seller Hub (Onboarding
   API); every pushed listing is sent for that one location.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from app.modules.marketplaces import adapters as base
from app.modules.marketplaces.adapters import AdapterError, ExternalLine, ExternalOrder, PushSkipped

PLATFORM = "Flipkart"
DEFAULT_ENDPOINT = "https://api.flipkart.net"
IST = ZoneInfo("Asia/Kolkata")
PAGE_SIZE = 20
#: 5000 results per search at 20 a page
MAX_PAGES = 250
PRE_DISPATCH = ("APPROVED", "PACKING_IN_PROGRESS", "PACKED", "FORM_FAILED", "READY_TO_DISPATCH")
POST_DISPATCH = ("SHIPPED", "DELIVERED", "PICKUP_COMPLETE")
CANCELLATION_TYPES = ("marketplaceCancellation", "sellerCancellation", "buyerCancellation")


def _ist(value: datetime) -> str:
    """Flipkart reads a date without a zone as IST."""
    return value.astimezone(IST).strftime("%Y-%m-%dT%H:%M:%S")


def _parse_date(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=IST)


class FlipkartAdapter:
    """Flipkart Seller API with credentials from ``LK_FLIPKART_*`` only."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        if not base.flipkart_configured():
            raise AdapterError("Flipkart credentials are not configured (LK_FLIPKART_* environment variables)")
        s = base.get_settings()
        self._client = client or httpx.Client(timeout=30)
        self._host = (s.flipkart_endpoint or DEFAULT_ENDPOINT).rstrip("/")
        if urlsplit(self._host).scheme != "https":
            raise AdapterError("LK_FLIPKART_ENDPOINT must be an https address")
        self._app_id = s.flipkart_app_id
        self._secret = s.flipkart_app_secret.get_secret_value()
        self._location = s.flipkart_location_id
        self._key = base.token_key("flipkart", self._host, self._app_id, self._secret)

    def _safe(self, text: str) -> str:
        return base.scrub(text, (self._secret,))

    # ---- auth ---------------------------------------------------------------------------------------------------
    def _fetch_token(self) -> tuple[str, int]:
        response = base.send(self._client, "GET", f"{self._host}/oauth-service/oauth/token", platform=PLATFORM,
                             label="sign-in", params={"grant_type": "client_credentials", "scope": "Seller_Api"},
                             auth=(self._app_id, self._secret))
        if response.status_code != 200:
            detail = self._safe(base.error_detail(response))
            raise AdapterError(f"Flipkart sign-in failed ({response.status_code}) {detail}".strip())
        body = response.json()
        token = body.get("access_token") if isinstance(body, dict) else None
        if not token:
            raise AdapterError("Flipkart sign-in returned no access token")
        return str(token), int(body.get("expires_in") or 3600)

    def _url(self, path_or_url: str) -> str:
        """An API path under ``{host}/sellers``, or a ``nextPageUrl`` (relative, or absolute on the same host)."""
        if path_or_url.startswith(("http://", "https://")):
            parts, host = urlsplit(path_or_url), urlsplit(self._host)
            if parts.scheme != "https" or parts.netloc != host.netloc:
                raise AdapterError("Flipkart returned a next-page link on another host; it was not followed")
            return path_or_url
        path = path_or_url if path_or_url.startswith("/") else f"/{path_or_url}"
        return f"{self._host}{path}" if path.startswith("/sellers/") else f"{self._host}/sellers{path}"

    def _request(self, method: str, path_or_url: str, **kwargs: Any) -> Any:
        url = self._url(path_or_url)
        label = f"{method} {urlsplit(url).path}"
        for fresh in (False, True):
            headers = {"Authorization": f"Bearer {base.cached_token(self._key, self._fetch_token)}",
                       "Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
            response = base.send(self._client, method, url, platform=PLATFORM, label=label, headers=headers, **kwargs)
            if response.status_code == 401 and not fresh:
                base.forget_token(self._key)
                continue
            if response.status_code >= 400:
                detail = self._safe(base.error_detail(response))
                raise AdapterError(f"Flipkart {label} failed ({response.status_code}) {detail}".strip())
            return response.json() if response.content else {}
        raise AssertionError("unreachable")  # pragma: no cover

    # ---- orders -------------------------------------------------------------------------------------------------
    def _searches(self, since: datetime, until: datetime) -> list[dict[str, Any]]:
        window = {"from": _ist(since), "to": _ist(until)}
        sort = {"field": "orderDate", "order": "asc"}
        page = {"pageSize": PAGE_SIZE}
        searches: list[dict[str, Any]] = [
            {"filter": {"type": "preDispatch", "states": list(PRE_DISPATCH), "orderDate": window}, "pagination": page, "sort": sort},
        ]
        for shipment_type in ("NORMAL", "SELF"):  # post-dispatch SELF and NORMAL shipments are asked separately
            searches.append({"filter": {"type": "postDispatch", "states": list(POST_DISPATCH), "shipmentTypes": [shipment_type],
                                        "orderDate": window}, "pagination": page, "sort": sort})
        for cancellation in CANCELLATION_TYPES:
            searches.append({"filter": {"type": "cancelled", "states": ["CANCELLED"], "cancellationType": cancellation,
                                        "cancellationDate": window}, "pagination": page})
        return searches

    def fetch_orders(self, since: datetime | None) -> list[ExternalOrder]:
        """Each order item once (``<orderId>/<orderItemId>``): new, shipped and cancelled since the last sync."""
        until = datetime.now(UTC)
        start = since or until - timedelta(days=1)
        out: dict[str, ExternalOrder] = {}
        for search in self._searches(start, until):
            body = self._request("POST", "/v3/shipments/filter/", json=search)
            for _ in range(MAX_PAGES):
                for shipment in body.get("shipments") or []:
                    for item in shipment.get("orderItems") or []:
                        order = self._order_item(item)
                        if order is not None and (order.status == "cancelled" or order.external_order_id not in out):
                            out[order.external_order_id] = order
                next_url = body.get("nextPageUrl")
                if not body.get("hasMore") or not next_url:
                    break
                body = self._request("GET", str(next_url))
        return list(out.values())

    @staticmethod
    def _order_item(item: dict[str, Any]) -> ExternalOrder | None:
        order_id, item_id = str(item.get("orderId") or "").strip(), str(item.get("orderItemId") or "").strip()
        sku = str(item.get("sku") or "").strip()
        ordered_at = _parse_date(item.get("orderDate"))
        if not order_id or not item_id or ordered_at is None:
            return None
        try:
            quantity = Decimal(str(item.get("quantity") or 0))
        except InvalidOperation:
            quantity = Decimal(0)
        status = "cancelled" if str(item.get("status") or "").upper() == "CANCELLED" else "open"
        lines = (ExternalLine(sku=sku, quantity=quantity),) if sku and quantity > 0 else ()
        return ExternalOrder(f"{order_id}/{item_id}"[:80], ordered_at, status, lines)

    # ---- stock --------------------------------------------------------------------------------------------------
    def get_product_type(self, sku: str) -> str | None:
        return None  # Flipkart pushes by FSN; it needs no product type

    def push_quantity(self, sku: str, quantity: int, *, product_type: str | None = None, external_id: str | None) -> None:
        fsn = (external_id or "").strip()
        if not fsn:
            raise PushSkipped(f"Add the Flipkart FSN to listing {sku} before stock is sent")
        body = {sku: {"product_id": fsn, "locations": [{"id": self._location, "inventory": max(0, int(quantity))}]}}
        result = self._request("POST", "/listings/v3/update/inventory", json=body)
        entry = result.get(sku) if isinstance(result, dict) else None
        if not isinstance(entry, dict):
            raise AdapterError(f"Flipkart did not confirm the stock for {sku}")
        if str(entry.get("status") or "").lower() in ("success", "warning"):
            return
        problems = [str(e.get("description") or e.get("code") or "") for e in
                    [*(entry.get("errors") or []), *(entry.get("attribute_errors") or [])] if isinstance(e, dict)]
        raise AdapterError(f"Flipkart refused the stock for {sku}: " + ("; ".join(p for p in problems if p)[:300] or "failure"))
