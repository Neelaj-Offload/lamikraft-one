"""Amazon Selling Partner API adapter (India: EU endpoint, marketplace ``A21TJRUUN4KGV``).

Verified against the SP-API documentation and models on 2026-12-14:

- Endpoint: India is served by the Europe endpoint ``https://sellingpartnerapi-eu.amazon.com`` (region eu-west-1)
  -- https://developer-docs.amazon.com/sp-api/docs/sp-api-endpoints
- Orders: Orders v0 is deprecated (2026-01-28) and removed on 2027-03-27, so orders come from Orders v2026-01-01
  ``searchOrders`` (``GET /orders/2026-01-01/orders``; ``lastUpdatedAfter``, ``marketplaceIds``,
  ``maxResultsPerPage`` 1-100, ``paginationToken`` from ``pagination.nextToken``; ``orders[].orderId``,
  ``createdTime``, ``fulfillment.fulfillmentStatus`` PENDING / PENDING_AVAILABILITY / UNSHIPPED / ... / CANCELLED,
  ``orderItems[].product.sellerSku`` and ``quantityOrdered``). ``includedData=FULFILLMENT`` only; buyer and
  recipient data (PII) are never requested.
  -- https://developer-docs.amazon.com/sp-api/docs/orders-api-migration-guide,
     https://github.com/amzn/selling-partner-api-models/blob/main/models/orders-api-model/orders_2026-01-01.json
- Product type: Listings Items 2021-08-01 ``getListingsItem`` (``GET /listings/2021-08-01/items/{sellerId}/{sku}``,
  ``marketplaceIds``, ``includedData=summaries``; ``summaries[].productType`` for the marketplace). A listing whose
  product type is not stored is read once before its first live push.
- Stock: Listings Items 2021-08-01 ``patchListingsItem`` on ``/attributes/fulfillment_availability``; a 200 answer
  can still carry ``status: INVALID`` with ``issues``, which is reported as an error.
- Settlements: ``GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2`` cannot be requested or scheduled (Amazon generates it);
  it is listed with Reports 2021-06-30 ``getReports`` (``reportTypes``, ``processingStatuses``, ``pageSize`` <= 100,
  ``createdSince`` default and maximum 90 days; ``nextToken`` must be sent alone) and downloaded through
  ``getReportDocument`` (a presigned ``url`` valid 5 minutes, ``compressionAlgorithm`` GZIP when compressed). The
  role is Finance and Accounting.
  -- https://developer-docs.amazon.com/sp-api/docs/report-type-values-settlement,
     https://github.com/amzn/selling-partner-api-models/blob/main/models/reports-api-model/reports_2021-06-30.json
- Throttling: a 429 is retryable with back-off; Retry-After is not promised, so the shared helper falls back to
  1, 2, 4 s -- https://developer-docs.amazon.com/sp-api/docs/usage-plans-and-rate-limits

Assumption (not stated in the model): a ``searchOrders`` next page repeats the original filters with
``paginationToken``.
"""

from __future__ import annotations

import gzip
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.modules.marketplaces import adapters as base
from app.modules.marketplaces.adapters import AdapterError, ExternalLine, ExternalOrder, PushSkipped

PLATFORM = "Amazon"
SETTLEMENT_REPORT_TYPE = "GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2"
#: reports are kept by Amazon for 90 days
REPORT_RETENTION_DAYS = 90
MAX_ORDER_PAGES = 50
MAX_REPORT_PAGES = 20
MAX_REPORT_BYTES = 50 * 1024 * 1024
_WAITING = frozenset({"PENDING", "PENDING_AVAILABILITY"})
#: searchOrders refuses a window that ends less than 2 minutes before now ("... at least 2 minutes before current
#: time"), which a second sync soon after the first asked for; the window starts at least this far back. Orders
#: seen twice are harmless: an order is imported once per channel.
ORDER_LAG = timedelta(minutes=3)


class AmazonHTTPError(AdapterError):
    """Amazon answered with an error status (kept so a caller can tell "not found" from a failure)."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class SettlementReportRef:
    report_id: str
    document_id: str
    created_at: datetime | None
    data_start: datetime | None
    data_end: datetime | None


def _iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _z(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class AmazonAdapter:
    """Selling Partner API with credentials from ``LK_AMAZON_*`` only."""

    def __init__(self, client: httpx.Client | None = None) -> None:
        if not base.amazon_configured():
            raise AdapterError("Amazon credentials are not configured (LK_AMAZON_* environment variables)")
        s = base.get_settings()
        self._client = client or httpx.Client(timeout=30)
        self._endpoint = s.amazon_endpoint.rstrip("/")
        self._marketplace = s.amazon_marketplace_id
        self._seller = s.amazon_seller_id
        self._client_id = s.amazon_lwa_client_id
        self._client_secret = s.amazon_lwa_client_secret.get_secret_value()
        self._refresh_token = s.amazon_refresh_token.get_secret_value()
        self._key = base.token_key("amazon", self._client_id, self._refresh_token)

    def _safe(self, text: str) -> str:
        return base.scrub(text, (self._client_secret, self._refresh_token))

    # ---- auth ---------------------------------------------------------------------------------------------------
    def _fetch_token(self) -> tuple[str, int]:
        response = base.send(self._client, "POST", base.LWA_TOKEN_URL, platform=PLATFORM, label="sign-in", data={
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "client_id": self._client_id,
            "client_secret": self._client_secret,
        })
        if response.status_code != 200:
            detail = self._safe(base.error_detail(response))
            raise AdapterError(f"Amazon sign-in failed ({response.status_code}) {detail}".strip())
        body = response.json()
        return str(body["access_token"]), int(body.get("expires_in") or 3600)

    def _access_token(self) -> str:
        return base.cached_token(self._key, self._fetch_token)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        label = f"{method} {path.split('?')[0]}"
        for fresh in (False, True):
            headers = {"x-amz-access-token": self._access_token(), "content-type": "application/json"}
            response = base.send(self._client, method, f"{self._endpoint}{path}", platform=PLATFORM, label=label,
                                 headers=headers, **kwargs)
            if response.status_code in (401, 403) and not fresh:
                base.forget_token(self._key)  # the cached token expired early or was revoked: sign in once more
                continue
            if response.status_code >= 400:
                detail = self._safe(base.error_detail(response))
                raise AmazonHTTPError(f"Amazon {label} failed ({response.status_code}) {detail}".strip(), response.status_code)
            return response.json() if response.content else {}
        raise AssertionError("unreachable")  # pragma: no cover

    # ---- orders -------------------------------------------------------------------------------------------------
    def fetch_orders(self, since: datetime | None) -> list[ExternalOrder]:
        """Orders updated since the last sync (or the last day), PII-free. Pending orders wait for a later sync."""
        now = datetime.now(UTC)
        after = min(since or now - timedelta(days=1), now - ORDER_LAG)
        filters: dict[str, Any] = {"marketplaceIds": self._marketplace, "lastUpdatedAfter": _z(after),
                                   "includedData": "FULFILLMENT", "maxResultsPerPage": 100}
        params = dict(filters)
        out: dict[str, ExternalOrder] = {}
        for _ in range(MAX_ORDER_PAGES):
            body = self._request("GET", "/orders/2026-01-01/orders", params=params)
            for order in body.get("orders") or []:
                parsed = self._order(order)
                if parsed is not None:
                    out[parsed.external_order_id] = parsed
            token = (body.get("pagination") or {}).get("nextToken")
            if not token:
                break
            params = {**filters, "paginationToken": token}
        return list(out.values())

    @staticmethod
    def _order(order: dict[str, Any]) -> ExternalOrder | None:
        status = str((order.get("fulfillment") or {}).get("fulfillmentStatus") or "").upper()
        if status in _WAITING:
            return None  # not yet confirmed by Amazon; picked up on a later sync
        ordered_at = _iso(order.get("createdTime"))
        if not order.get("orderId") or ordered_at is None:
            return None
        lines: list[ExternalLine] = []
        for item in order.get("orderItems") or []:
            sku = str((item.get("product") or {}).get("sellerSku") or "").strip()
            try:
                quantity = Decimal(str(item.get("quantityOrdered") or 0))
            except InvalidOperation:
                quantity = Decimal(0)
            if sku and quantity > 0:
                lines.append(ExternalLine(sku=sku, quantity=quantity))
        return ExternalOrder(str(order["orderId"]), ordered_at, "cancelled" if status == "CANCELLED" else "open", tuple(lines))

    # ---- product type -------------------------------------------------------------------------------------------
    def get_product_type(self, sku: str) -> str | None:
        """The listing's Amazon product type (``summaries[].productType``); None when Amazon has none for it."""
        path = f"/listings/2021-08-01/items/{quote(self._seller, safe='')}/{quote(sku, safe='')}"
        try:
            body = self._request("GET", path, params={"marketplaceIds": self._marketplace, "includedData": "summaries"})
        except AmazonHTTPError as exc:
            if exc.status_code == 404:
                return None  # Amazon does not know the SKU: the push is skipped with its reason
            raise
        summaries = [s for s in body.get("summaries") or [] if isinstance(s, dict)]
        mine = [s for s in summaries if s.get("marketplaceId") in (None, self._marketplace)] or summaries
        value = str((mine[0] if mine else {}).get("productType") or "").strip()
        return value or None

    # ---- stock --------------------------------------------------------------------------------------------------
    def push_quantity(self, sku: str, quantity: int, *, product_type: str | None, external_id: str | None = None) -> None:
        if not product_type:
            raise PushSkipped(f"Set the Amazon product type on listing {sku} before stock is sent")
        body = {
            "productType": product_type,
            "patches": [{
                "op": "replace",
                "path": "/attributes/fulfillment_availability",
                "value": [{"fulfillment_channel_code": "DEFAULT", "quantity": max(0, int(quantity))}],
            }],
        }
        result = self._request("PATCH", f"/listings/2021-08-01/items/{quote(self._seller, safe='')}/{quote(sku, safe='')}",
                               params={"marketplaceIds": self._marketplace}, json=body)
        if str(result.get("status", "ACCEPTED")).upper() == "INVALID":
            issues = [str(i.get("message") or i.get("code") or "") for i in result.get("issues") or [] if isinstance(i, dict)]
            raise AdapterError(f"Amazon refused the stock for {sku}: " + ("; ".join(i for i in issues if i)[:300] or "invalid"))

    # ---- settlement reports -------------------------------------------------------------------------------------
    def list_settlement_reports(self, created_since: datetime | None = None) -> list[SettlementReportRef]:
        """Settlement reports Amazon generated (flat file v2, processed), oldest first."""
        floor = datetime.now(UTC) - timedelta(days=REPORT_RETENTION_DAYS - 1)
        since = max(created_since, floor) if created_since else floor
        params: dict[str, Any] = {"reportTypes": SETTLEMENT_REPORT_TYPE, "processingStatuses": "DONE",
                                  "pageSize": 100, "createdSince": _z(since)}
        refs: list[SettlementReportRef] = []
        for _ in range(MAX_REPORT_PAGES):
            body = self._request("GET", "/reports/2021-06-30/reports", params=params)
            for report in body.get("reports") or []:
                if report.get("reportDocumentId") and report.get("reportId") and report.get("processingStatus", "DONE") == "DONE":
                    refs.append(SettlementReportRef(
                        report_id=str(report["reportId"]), document_id=str(report["reportDocumentId"]),
                        created_at=_iso(report.get("createdTime")), data_start=_iso(report.get("dataStartTime")),
                        data_end=_iso(report.get("dataEndTime")),
                    ))
            token = body.get("nextToken")
            if not token:
                break
            params = {"nextToken": token}  # the token is sent alone
        refs.sort(key=lambda r: (r.created_at or datetime.min.replace(tzinfo=UTC), r.report_id))
        return refs

    def download_report(self, document_id: str) -> bytes:
        """The report file's bytes (unzipped when Amazon compressed it)."""
        doc = self._request("GET", f"/reports/2021-06-30/documents/{quote(document_id, safe='')}")
        url = str(doc.get("url") or "")
        if urlsplit(url).scheme != "https":
            raise AdapterError("Amazon did not return a secure download link for the report")
        response = base.send(self._client, "GET", url, platform=PLATFORM, label="report download")
        if response.status_code != 200:
            raise AdapterError(f"Amazon report download failed ({response.status_code})")
        data = response.content
        if len(data) > MAX_REPORT_BYTES:
            raise AdapterError("The Amazon report is larger than 50 MB; download it from Seller Central and upload it")
        if str(doc.get("compressionAlgorithm") or "").upper() == "GZIP":
            try:
                data = gzip.decompress(data)
            except (OSError, EOFError):
                raise AdapterError("The Amazon report could not be unzipped") from None
        return data
