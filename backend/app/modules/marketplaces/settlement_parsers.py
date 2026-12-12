"""Settlement report parsers (December scope L2): one sheet in, signed amounts with their headings out.

Pure functions over the rows the import readers produce (every cell is text). Three layouts:

- ``amazon``: the Amazon settlement flat file v2 (tab-separated ``.txt`` or a CSV/XLSX copy). One row per amount:
  ``amount-type`` / ``amount-description`` / ``amount``; the first row carries the settlement id, period and total.
- ``flipkart``: the Flipkart settlement report: one row per order item with one column per amount (Sale Amount,
  Commission, Fixed Fee, TCS ...). Title or group rows above the real header are skipped. When the fee and tax
  components are present the aggregate columns (Marketplace Fee, Taxes) are not counted again.
- ``generic``: the template for Pepperfry and the website: order id, SKU, heading, amount (kind, quantity and date
  optional).

Headings are kept exactly as the report writes them. Each line is a ``sale``, a ``deduction`` or ``other``; units
sold sit on one sale line per order item (negative for a refund) so they are never counted twice.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

PARSERS = ("amazon", "flipkart", "generic")
KINDS = ("sale", "deduction", "other")
GENERIC_COLUMNS = ("order_id", "sku", "heading", "amount", "kind", "quantity", "date")
MAX_ERRORS = 20


@dataclass(frozen=True)
class ParsedLine:
    row_no: int
    order_id: str | None
    sku: str | None
    heading: str
    amount: Decimal
    kind: str
    quantity: Decimal | None = None
    posted_on: date | None = None


@dataclass
class ParsedSettlement:
    lines: list[ParsedLine] = field(default_factory=list)
    currency: str = "INR"
    external_ref: str | None = None
    period_from: date | None = None
    period_to: date | None = None
    #: (row number, message) for rows that could not be read
    errors: list[tuple[int, str]] = field(default_factory=list)


class SettlementFormatError(ValueError):
    """The sheet is not in the layout the parser reads (a required column is missing)."""


# ---- cell helpers -------------------------------------------------------------------------------------------------
def norm(header: str) -> str:
    """``"Commission (Rs.)"`` -> ``"commission"``; ``"amount-type"`` -> ``"amount type"``: for matching only."""
    text = header.lower().replace(" ", " ")
    text = re.sub(r"\((?:rs\.?|inr|₹|%)\)", " ", text)
    text = re.sub(r"[^a-z0-9%]+", " ", text)
    return " ".join(text.split())


_AMOUNT_NOISE = re.compile(r"(?i)(?:rs\.?|inr|₹|\s|,)")


def parse_amount(text: str) -> Decimal | None:
    """``"1,234.50"``, ``"-12"``, ``"(12.50)"``, ``"₹ 99"`` -> Decimal; blank -> None; anything else -> ValueError."""
    raw = (text or "").strip()
    if not raw or raw in {"-", "—"}:
        return None
    negative = raw.startswith("(") and raw.endswith(")")
    if negative:
        raw = raw[1:-1]
    cleaned = _AMOUNT_NOISE.sub("", raw)
    try:
        value = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"{text!r} is not an amount") from exc
    if not value.is_finite():
        raise ValueError(f"{text!r} is not an amount")
    return -value if negative else value


_DATE_PATTERNS = (
    (re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})"), ("y", "m", "d")),
    (re.compile(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4})"), ("d", "m", "y")),
)


def parse_date(text: str) -> date | None:
    """ISO (``2026-10-05``, with or without a time) or day first (``05.10.2026``, ``05/10/2026``); else None."""
    raw = (text or "").strip()
    for pattern, order in _DATE_PATTERNS:
        match = pattern.match(raw)
        if match:
            parts = dict(zip(order, (int(g) for g in match.groups()), strict=True))
            try:
                return date(parts["y"], parts["m"], parts["d"])
            except ValueError:
                return None
    for fmt in ("%b %d, %Y", "%d %b %Y", "%d-%b-%Y", "%d-%b-%y"):
        try:
            return datetime.strptime(raw[:12].strip(), fmt).date()
        except ValueError:
            continue
    return None


def _text(value: str | None, limit: int = 80) -> str | None:
    cleaned = (value or "").strip()
    return cleaned[:limit] or None


def _column(headers: Iterable[str], *names: str) -> str | None:
    """The first header whose normalised text is one of ``names``."""
    wanted = {norm(n) for n in names}
    return next((h for h in headers if norm(h) in wanted), None)


def _require(headers: Sequence[str], parser: str, **columns: tuple[str, ...]) -> dict[str, str]:
    found: dict[str, str] = {}
    missing: list[str] = []
    for key, names in columns.items():
        column = _column(headers, *names)
        if column is None:
            missing.append(names[0])
        else:
            found[key] = column
    if missing:
        raise SettlementFormatError(f"This is not a {parser} settlement report: no column " + ", ".join(repr(m) for m in missing))
    return found


def _currency(text: str | None) -> str | None:
    code = (text or "").strip().upper()
    return code if re.fullmatch(r"[A-Z]{3}", code) else None


# ---- Amazon settlement flat file v2 -------------------------------------------------------------------------------
AMAZON_SALE_TYPES = {"itemprice"}
AMAZON_DEDUCTION_TYPES = {"itemfees", "itemwithheldtax", "itemtds", "promotion", "cost of advertising", "servicefee"}


def parse_amazon(headers: Sequence[str], rows: Sequence[tuple[int, dict[str, str]]]) -> ParsedSettlement:
    cols = _require(headers, "Amazon", amount=("amount",), amount_type=("amount-type",),
                    description=("amount-description",))
    order_col = _column(headers, "order-id")
    sku_col = _column(headers, "sku")
    qty_col = _column(headers, "quantity-purchased")
    posted_col = _column(headers, "posted-date", "posted-date-time")
    item_col = _column(headers, "order-item-code", "merchant-order-item-id")
    txn_col = _column(headers, "transaction-type")
    ref_col, start_col = _column(headers, "settlement-id"), _column(headers, "settlement-start-date")
    end_col, currency_col = _column(headers, "settlement-end-date"), _column(headers, "currency")
    out = ParsedSettlement()
    units_given: set[tuple[str | None, str | None, str]] = set()
    for row_no, row in rows:
        def get(column: str | None, row: dict[str, str] = row) -> str:
            return row.get(column, "") if column else ""

        out.external_ref = out.external_ref or _text(get(ref_col))
        out.period_from = out.period_from or parse_date(get(start_col))
        out.period_to = out.period_to or parse_date(get(end_col))
        out.currency = _currency(get(currency_col)) or out.currency
        amount_type = get(cols["amount_type"]).strip()
        try:
            amount = parse_amount(get(cols["amount"]))
        except ValueError as exc:
            out.errors.append((row_no, str(exc)))
            continue
        if amount is None or not amount_type:
            continue  # the summary row, or a row without an amount
        heading = (get(cols["description"]).strip() or amount_type)[:120]
        key = norm(amount_type).replace(" ", "")
        if key in AMAZON_SALE_TYPES:
            kind = "sale"
        elif key in {t.replace(" ", "") for t in AMAZON_DEDUCTION_TYPES} or amount < 0:
            kind = "deduction"
        else:
            kind = "other"
        order_id, sku = _text(get(order_col)), _text(get(sku_col))
        quantity: Decimal | None = None
        if kind == "sale" and qty_col:
            try:
                units = parse_amount(get(qty_col))
            except ValueError:
                units = None
            txn = get(txn_col).strip().lower()
            group = (order_id, _text(get(item_col)) or sku, "refund" if "refund" in txn else "order")
            if units and group not in units_given:
                units_given.add(group)
                quantity = -abs(units) if group[2] == "refund" else abs(units)
        out.lines.append(ParsedLine(row_no, order_id, sku, heading, amount, kind, quantity, parse_date(get(posted_col))))
    return out


# ---- Flipkart settlement report -----------------------------------------------------------------------------------
FLIPKART_SALE = ("sale amount", "total offer amount", "my share", "customer shipping amount", "customer add ons amount",
                 "refund")
FLIPKART_OTHER = ("offer adjustments", "protection fund")
FLIPKART_FEES = ("commission", "fixed fee", "collection fee", "pick and pack fee", "shipping fee", "reverse shipping fee",
                 "shipping fee waiver", "no cost emi fee", "franchise fee", "ads fee")
FLIPKART_TAXES = ("tcs", "tds", "gst on mp fees")
#: aggregates counted only when none of their components is in the sheet
FLIPKART_AGGREGATES = {"marketplace fee": FLIPKART_FEES, "taxes": FLIPKART_TAXES}
FLIPKART_SKIP = ("settlement value", "commission rate", "commission rate %", "neft id", "neft type", "order id",
                 "order item id", "seller sku", "sku", "quantity", "date", "order date", "dispatch date",
                 "settlement date", "payment date", "product sub category", "fsn", "invoice id")


def _reheader(headers: Sequence[str], rows: Sequence[tuple[int, dict[str, str]]], marker: str) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """Use the first row holding ``marker`` (e.g. "Order ID") as the header when the sheet starts with title rows."""
    if _column(headers, marker):
        return list(headers), list(rows)
    for index, (_, row) in enumerate(rows[:15]):
        values = [row.get(h, "") for h in headers]
        if any(norm(v) == norm(marker) for v in values):
            new_headers: list[str] = []
            seen: dict[str, int] = {}
            for i, value in enumerate(values):
                text = value.strip() or f"column_{i + 1}"
                seen[text] = seen.get(text, 0) + 1
                new_headers.append(text if seen[text] == 1 else f"{text} ({seen[text]})")
            rebuilt = [(n, {new_headers[i]: r.get(h, "") for i, h in enumerate(headers)}) for n, r in rows[index + 1:]]
            return new_headers, rebuilt
    return list(headers), list(rows)


def parse_flipkart(headers: Sequence[str], rows: Sequence[tuple[int, dict[str, str]]]) -> ParsedSettlement:
    headers, rows = _reheader(headers, rows, "Order ID")
    _require(headers, "Flipkart", order=("order id",))
    order_col = _column(headers, "order id")
    sku_col = _column(headers, "seller sku", "sku")
    qty_col = _column(headers, "quantity")
    date_col = _column(headers, "settlement date", "payment date", "date", "order date")
    ref_col = _column(headers, "neft id")
    normalised = {h: norm(h) for h in headers}
    present = set(normalised.values())
    amount_columns: list[tuple[str, str]] = []
    for header, name in normalised.items():
        if name in FLIPKART_SKIP:
            continue
        if name in FLIPKART_SALE:
            amount_columns.append((header, "sale"))
        elif name in FLIPKART_OTHER:
            amount_columns.append((header, "other"))
        elif name in FLIPKART_AGGREGATES:
            if not present.intersection(FLIPKART_AGGREGATES[name]):
                amount_columns.append((header, "deduction"))
        elif name in FLIPKART_FEES or name in FLIPKART_TAXES or name.endswith((" fee", " fees")):
            amount_columns.append((header, "deduction"))
    if not amount_columns:
        raise SettlementFormatError("This is not a Flipkart settlement report: no amount columns (Sale Amount, Commission ...)")
    out = ParsedSettlement()
    for row_no, row in rows:
        order_id = _text(row.get(order_col or "", ""))
        if order_id is None:
            continue  # totals and blank rows
        if out.external_ref is None and ref_col:
            out.external_ref = _text(row.get(ref_col, ""))
        sku = _text(row.get(sku_col, "")) if sku_col else None
        posted = parse_date(row.get(date_col, "")) if date_col else None
        if posted:
            out.period_from = min(out.period_from or posted, posted)
            out.period_to = max(out.period_to or posted, posted)
        try:
            units = parse_amount(row.get(qty_col, "")) if qty_col else None
        except ValueError:
            units = None
        parsed: list[tuple[str, str, Decimal]] = []
        failed = False
        for header, kind in amount_columns:
            try:
                amount = parse_amount(row.get(header, ""))
            except ValueError as exc:
                out.errors.append((row_no, f"{header}: {exc}"))
                failed = True
                continue
            if amount:
                parsed.append((header, kind, amount))
        if failed:
            continue
        unit_line = next((i for i, (h, k, _) in enumerate(parsed) if k == "sale" and norm(h) == "sale amount"), None)
        refund_line = next((i for i, (h, _, _) in enumerate(parsed) if norm(h) == "refund"), None) if unit_line is None else None
        for i, (header, kind, amount) in enumerate(parsed):
            quantity = None
            if units and i == unit_line:
                quantity = abs(units)
            elif units and i == refund_line:
                quantity = -abs(units)
            out.lines.append(ParsedLine(row_no, order_id, sku, header.strip()[:120], amount, kind, quantity, posted))
    return out


# ---- generic template -----------------------------------------------------------------------------------------
GENERIC_SALE_HEADINGS = {"sale", "sales", "sale amount", "principal", "item price", "product price", "selling price", "order value"}


def parse_generic(headers: Sequence[str], rows: Sequence[tuple[int, dict[str, str]]]) -> ParsedSettlement:
    cols = _require(headers, "template", heading=("heading",), amount=("amount",))
    order_col = _column(headers, "order_id", "order id")
    sku_col = _column(headers, "sku", "channel sku", "seller sku")
    kind_col = _column(headers, "kind")
    qty_col = _column(headers, "quantity", "units")
    date_col = _column(headers, "date", "posted date")
    out = ParsedSettlement()
    for row_no, row in rows:
        heading = (row.get(cols["heading"], "") or "").strip()[:120]
        try:
            amount = parse_amount(row.get(cols["amount"], ""))
            units = parse_amount(row.get(qty_col, "")) if qty_col else None
        except ValueError as exc:
            out.errors.append((row_no, str(exc)))
            continue
        if amount is None:
            continue
        if not heading:
            out.errors.append((row_no, "the heading is empty"))
            continue
        given = (row.get(kind_col, "") if kind_col else "").strip().lower()
        if given and given not in KINDS:
            out.errors.append((row_no, f"kind {given!r} is not sale, deduction or other"))
            continue
        kind = given or ("sale" if norm(heading) in GENERIC_SALE_HEADINGS else "deduction" if amount < 0 else "other")
        posted = parse_date(row.get(date_col, "")) if date_col else None
        if posted:
            out.period_from = min(out.period_from or posted, posted)
            out.period_to = max(out.period_to or posted, posted)
        quantity = units if units and kind == "sale" else None
        out.lines.append(ParsedLine(row_no, _text(row.get(order_col, "")) if order_col else None,
                                    _text(row.get(sku_col, "")) if sku_col else None, heading, amount, kind, quantity, posted))
    return out


def parse(parser: str, headers: Sequence[str], rows: Sequence[tuple[int, dict[str, str]]]) -> ParsedSettlement:
    if parser == "amazon":
        return parse_amazon(headers, rows)
    if parser == "flipkart":
        return parse_flipkart(headers, rows)
    if parser == "generic":
        return parse_generic(headers, rows)
    raise SettlementFormatError(f"unknown settlement layout {parser!r}")


def parser_for(channel_kind: str) -> str:
    """Amazon and Flipkart read their own reports; Pepperfry and the website use the template."""
    return channel_kind if channel_kind in ("amazon", "flipkart") else "generic"
