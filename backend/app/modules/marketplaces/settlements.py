"""Settlement reports (December scope L2): upload a channel's settlement file, keep every amount under its heading,
and read the payout by product.

The file arrives through the platform file store (``POST /api/v1/files?purpose=import``); the import reads it once,
parses it with the channel's layout (``settlement_parsers``), maps each channel SKU to a catalogue product through the
channel's listings and stores the lines. Unmapped SKUs are kept and listed, never dropped. The same file is imported
once per channel (409 ``settlement_already_imported``).

A Live Amazon channel can also pull its settlement reports (``fetch_settlements``): Amazon generates the flat file v2
reports; they are listed, downloaded, stored in the file store and imported through the same path. A report imports
once: it is skipped when a settlement from the same report (file name) or the same bytes already exists. Flipkart's
reports API is a paid partner-only service, so Flipkart settlements stay an upload.
Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L2), docs/runbooks/marketplace-live.md
"""

from __future__ import annotations

import hashlib
import uuid
from collections import defaultdict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.core.csv_safe import write_csv
from app.core.db.base import new_id
from app.core.errors import Conflict, NotFound, ServiceUnavailable, ValidationFailed
from app.core.money import CURRENCY_EXPONENT, MONEY_STORAGE_PLACES, quantize_money
from app.modules.catalogue.models import Product
from app.modules.imports.readers import read_file
from app.modules.marketplaces import settlement_parsers as parsers
from app.modules.marketplaces.models import (
    MarketplaceChannel,
    MarketplaceListing,
    MarketplaceSettlement,
    MarketplaceSettlementLine,
)
from app.platform.service import query
from app.platform.uow import UnitOfWork

READ = "marketplaces.settlement.read"
IMPORT = "marketplaces.settlement.import"
IMPORTED = "marketplaces.settlement.imported"
_MAX_AMOUNT = Decimal("1e14")

Parser = Literal["amazon", "flipkart", "generic"]


# ---- schemas -------------------------------------------------------------------------------------------------
class SettlementImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: a CSV, TXT or XLSX stored through ``POST /api/v1/files?purpose=import``
    file_id: uuid.UUID
    #: the layout; defaults to the channel's own (Amazon, Flipkart) or the generic template
    parser: Parser | None = None
    #: the period when the report does not carry one (it wins over the report's when given)
    period_from: date | None = None
    period_to: date | None = None


class SettlementRead(BaseModel):
    id: uuid.UUID
    channel_id: uuid.UUID
    parser: Parser
    external_ref: str | None
    period_from: date | None
    period_to: date | None
    source_file_id: uuid.UUID
    source_file_name: str
    uploaded_by_name: str | None
    uploaded_at: datetime
    currency: str
    gross: str
    deductions: str
    other: str
    net: str
    line_count: int
    unmapped_count: int


class HeadingTotal(BaseModel):
    heading: str
    kind: Literal["sale", "deduction", "other"]
    amount: str
    lines: int


class UnmappedSku(BaseModel):
    channel_sku: str
    lines: int
    amount: str


class SettlementDetail(SettlementRead):
    headings: list[HeadingTotal]
    unmapped_skus: list[UnmappedSku]


class ProductPayout(BaseModel):
    """One product (or one unmapped SKU, or the amounts not tied to any SKU) of a settlement."""

    product_id: uuid.UUID | None
    product_key: str | None
    product_name: str | None
    design_no: str | None
    #: set for an unmapped SKU row
    channel_sku: str | None
    mapped: bool
    units: str
    gross: str
    #: heading -> signed amount, for every deduction heading of the settlement (zero when the product has none)
    deductions: dict[str, str]
    other: str
    net: str


class FetchedReport(BaseModel):
    """One Amazon settlement report looked at by a fetch."""

    report_id: str
    outcome: Literal["imported", "skipped", "failed"]
    #: why it was skipped or failed (already imported, unreadable ...)
    reason: str | None = None
    settlement_id: uuid.UUID | None = None
    period_from: date | None = None
    period_to: date | None = None
    net: str | None = None


class SettlementFetchResult(BaseModel):
    channel_id: uuid.UUID
    imported: int
    skipped: int
    failed: int
    reports: list[FetchedReport]
    #: more reports are waiting than one fetch takes; fetch again
    more_available: bool


class SettlementReport(BaseModel):
    settlement: SettlementRead
    #: the deduction headings in the order of their size, as the report wrote them
    deduction_headings: list[str]
    rows: list[ProductPayout]
    totals: ProductPayout


# ---- helpers -------------------------------------------------------------------------------------------------
def _money(value: Decimal, currency: str) -> str:
    return format(quantize_money(value, currency), "f")


def _units(value: Decimal) -> str:
    return format(value.normalize(), "f") if value else "0"


def _channel(uow: UnitOfWork, channel_id: uuid.UUID) -> MarketplaceChannel:
    row = uow.session.scalars(select(MarketplaceChannel).where(
        MarketplaceChannel.id == channel_id, MarketplaceChannel.company_id == uow.actor.company_id)).first()
    if row is None:
        raise NotFound(code="not_found", resource_type="marketplaces.channel")
    return row


def _settlement(uow: UnitOfWork, settlement_id: uuid.UUID) -> MarketplaceSettlement:
    row = uow.session.scalars(select(MarketplaceSettlement).where(
        MarketplaceSettlement.id == settlement_id, MarketplaceSettlement.company_id == uow.actor.company_id)).first()
    if row is None:
        raise NotFound(code="not_found", resource_type="marketplaces.settlement")
    return row


def _user_names(uow: UnitOfWork, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    from app.platform.identity.models import AppUser

    if not ids:
        return {}
    rows = uow.session.execute(select(AppUser.id, func.coalesce(AppUser.full_name, AppUser.display_name))
                               .where(AppUser.id.in_(ids))).all()
    return {user_id: name for user_id, name in rows}


def _read(s: MarketplaceSettlement, names: dict[uuid.UUID, str]) -> SettlementRead:
    c = s.currency
    return SettlementRead(
        id=s.id, channel_id=s.channel_id, parser=s.parser, external_ref=s.external_ref,  # type: ignore[arg-type]
        period_from=s.period_from, period_to=s.period_to, source_file_id=s.source_file_id,
        source_file_name=s.source_file_name, uploaded_by_name=names.get(s.uploaded_by) if s.uploaded_by else None,
        uploaded_at=s.created_at, currency=c, gross=_money(s.gross_amount, c), deductions=_money(s.deductions_amount, c),
        other=_money(s.other_amount, c), net=_money(s.net_amount, c), line_count=s.line_count,
        unmapped_count=s.unmapped_count,
    )


def _invalid(message: str, code: str, errors: list[tuple[int, str]] | None = None) -> ValidationFailed:
    details = [{"loc": ["body", "file_id"], "msg": message, "code": code}]
    for row_no, problem in (errors or [])[: parsers.MAX_ERRORS]:
        details.append({"loc": ["file", "row", row_no], "msg": problem, "code": "row_unreadable"})
    return ValidationFailed(message, errors=details)


# ---- import ----------------------------------------------------------------------------------------------------
def import_settlement(uow: UnitOfWork, channel_id: uuid.UUID, data: SettlementImport) -> MarketplaceSettlement:
    from app.platform.files import service as files
    from app.platform.files.storage import get_storage

    uow.actor.require(IMPORT)
    ch = _channel(uow, channel_id)
    obj = files.get_readable(uow, data.file_id)
    if obj.kind not in ("csv", "xlsx", "txt"):
        raise _invalid("Settlement reports are read from CSV, TXT or XLSX files", "unsupported_file")
    if data.period_from and data.period_to and data.period_from > data.period_to:
        raise ValidationFailed("The period ends before it starts", errors=[
            {"loc": ["body", "period_to"], "msg": "before period_from", "code": "period_order"}])
    if uow.session.scalar(select(MarketplaceSettlement.id).where(
            MarketplaceSettlement.company_id == uow.actor.company_id, MarketplaceSettlement.channel_id == ch.id,
            MarketplaceSettlement.source_sha256 == obj.sha256)):
        raise Conflict("This file was already imported for the channel", code="settlement_already_imported")
    with get_storage().open(obj.storage_key) as fh:
        payload = fh.read()
    if hashlib.sha256(payload).hexdigest() != obj.sha256:
        raise Conflict("The stored file does not match its checksum", code="file_checksum_mismatch")
    sheet = read_file(payload, obj.original_name)
    layout = data.parser or parsers.parser_for(ch.kind)
    try:
        parsed = parsers.parse(layout, sheet.headers, sheet.rows)
    except parsers.SettlementFormatError as exc:
        raise _invalid(str(exc), "wrong_layout") from exc
    if parsed.errors:
        raise _invalid(f"{len(parsed.errors)} rows could not be read; nothing was imported", "rows_unreadable", parsed.errors)
    if not parsed.lines:
        raise _invalid("The file has no amounts to import", "no_amounts")
    if parsed.currency not in CURRENCY_EXPONENT:
        raise _invalid(f"The report is in {parsed.currency}, which is not an enabled currency", "currency_not_enabled")
    too_big = [(ln.row_no, "the amount is too large") for ln in parsed.lines if abs(ln.amount) >= _MAX_AMOUNT]
    if too_big:
        raise _invalid("Some amounts are too large", "rows_unreadable", too_big)

    skus = {ln.sku for ln in parsed.lines if ln.sku}
    mapped: dict[str, uuid.UUID] = {sku: pid for sku, pid in uow.session.execute(
        select(MarketplaceListing.channel_sku, MarketplaceListing.product_id).where(
            MarketplaceListing.company_id == uow.actor.company_id, MarketplaceListing.channel_id == ch.id,
            MarketplaceListing.channel_sku.in_(skus)))} if skus else {}
    totals: dict[str, Decimal] = defaultdict(Decimal)
    settlement = MarketplaceSettlement(
        id=new_id(), company_id=uow.actor.company_id, channel_id=ch.id, parser=layout, external_ref=parsed.external_ref,
        period_from=data.period_from or parsed.period_from, period_to=data.period_to or parsed.period_to,
        source_file_id=obj.id, source_file_name=(obj.original_name or "settlement")[:255], source_sha256=obj.sha256,
        uploaded_by=uow.actor.user_id, currency=parsed.currency, gross_amount=Decimal(0), deductions_amount=Decimal(0),
        other_amount=Decimal(0), net_amount=Decimal(0), line_count=len(parsed.lines),
        unmapped_count=len(skus - set(mapped)),
    )
    if settlement.period_from and settlement.period_to and settlement.period_from > settlement.period_to:
        settlement.period_from, settlement.period_to = settlement.period_to, settlement.period_from
    uow.add(settlement)
    uow.flush()
    now = uow.now()
    rows = []
    for ln in parsed.lines:
        amount = ln.amount.quantize(MONEY_STORAGE_PLACES, rounding=ROUND_HALF_UP)
        totals[ln.kind] += amount
        rows.append(MarketplaceSettlementLine(
            id=new_id(), company_id=uow.actor.company_id, settlement_id=settlement.id, row_no=ln.row_no,
            order_id=ln.order_id, channel_sku=ln.sku, product_id=mapped.get(ln.sku) if ln.sku else None,
            heading=ln.heading, amount=amount, kind=ln.kind, quantity=ln.quantity, posted_on=ln.posted_on,
            created_at=now, updated_at=now,
        ))
    uow.session.add_all(rows)
    settlement.gross_amount = totals["sale"]
    settlement.deductions_amount = totals["deduction"]
    settlement.other_amount = totals["other"]
    settlement.net_amount = totals["sale"] + totals["deduction"] + totals["other"]
    uow.flush()
    uow.audit("marketplaces.settlement.imported", resource_type="marketplaces.settlement", resource_id=settlement.id,
              resource_label=settlement.source_file_name,
              details={"channel": ch.code, "parser": layout, "lines": settlement.line_count, "unmapped": settlement.unmapped_count})
    uow.emit(IMPORTED, aggregate_id=settlement.id, aggregate_version=None, payload={
        "channel_id": str(ch.id), "settlement_id": str(settlement.id), "parser": layout,
        "line_count": settlement.line_count, "unmapped_count": settlement.unmapped_count,
    })
    return settlement


# ---- reads -----------------------------------------------------------------------------------------------------
@query(READ)
def list_settlements(uow: UnitOfWork, channel_id: uuid.UUID) -> list[SettlementRead]:
    ch = _channel(uow, channel_id)
    rows = list(uow.session.scalars(select(MarketplaceSettlement).where(
        MarketplaceSettlement.company_id == uow.actor.company_id, MarketplaceSettlement.channel_id == ch.id)
        .order_by(MarketplaceSettlement.period_to.desc().nulls_last(), MarketplaceSettlement.created_at.desc()).limit(200)))
    names = _user_names(uow, {r.uploaded_by for r in rows if r.uploaded_by})
    return [_read(r, names) for r in rows]


@query(READ)
def get_settlement(uow: UnitOfWork, settlement_id: uuid.UUID) -> SettlementDetail:
    s = _settlement(uow, settlement_id)
    L = MarketplaceSettlementLine
    headings = uow.session.execute(
        select(L.heading, L.kind, func.sum(L.amount), func.count()).where(L.company_id == s.company_id, L.settlement_id == s.id)
        .group_by(L.heading, L.kind).order_by(L.kind.desc(), func.abs(func.sum(L.amount)).desc(), L.heading)).all()
    unmapped = uow.session.execute(
        select(L.channel_sku, func.count(), func.sum(L.amount)).where(
            L.company_id == s.company_id, L.settlement_id == s.id, L.channel_sku.is_not(None), L.product_id.is_(None))
        .group_by(L.channel_sku).order_by(L.channel_sku)).all()
    names = _user_names(uow, {s.uploaded_by} if s.uploaded_by else set())
    return SettlementDetail(
        **_read(s, names).model_dump(),
        headings=[HeadingTotal(heading=h, kind=k, amount=_money(Decimal(a), s.currency), lines=int(n)) for h, k, a, n in headings],
        unmapped_skus=[UnmappedSku(channel_sku=sku, lines=int(n), amount=_money(Decimal(a), s.currency)) for sku, n, a in unmapped],
    )


@query(READ)
def report_by_product(uow: UnitOfWork, settlement_id: uuid.UUID) -> SettlementReport:
    """Per product (and design no): units, gross sales, each deduction heading, other amounts and the net payout.
    Unmapped SKUs get a row each; amounts with no SKU (account fees, reserves) share one row."""
    s = _settlement(uow, settlement_id)
    L = MarketplaceSettlementLine
    lines = uow.session.execute(
        select(L.product_id, L.channel_sku, L.heading, L.kind, func.sum(L.amount), func.coalesce(func.sum(L.quantity), 0))
        .where(L.company_id == s.company_id, L.settlement_id == s.id)
        .group_by(L.product_id, L.channel_sku, L.heading, L.kind)).all()
    Key = tuple[uuid.UUID | None, str | None]
    groups: dict[Key, dict[str, object]] = {}
    heading_size: dict[str, Decimal] = defaultdict(Decimal)

    def bucket(key: Key) -> dict[str, object]:
        return groups.setdefault(key, {"units": Decimal(0), "gross": Decimal(0), "other": Decimal(0),
                                       "deductions": defaultdict(Decimal)})

    for product_id, sku, heading, kind, amount, units in lines:
        key: Key = (product_id, None) if product_id else (None, sku)
        g = bucket(key)
        amount, units = Decimal(amount), Decimal(units)
        g["units"] = g["units"] + units  # type: ignore[operator]
        if kind == "sale":
            g["gross"] = g["gross"] + amount  # type: ignore[operator]
        elif kind == "deduction":
            g["deductions"][heading] += amount  # type: ignore[index]
            heading_size[heading] += amount
        else:
            g["other"] = g["other"] + amount  # type: ignore[operator]
    headings = sorted(heading_size, key=lambda h: (-abs(heading_size[h]), h))
    product_ids = [k[0] for k in groups if k[0]]
    products = {pid: (key, name, design) for pid, key, name, design in uow.session.execute(
        select(Product.id, Product.product_key, Product.product_name, Product.design_no).where(Product.id.in_(product_ids)))} if product_ids else {}
    c = s.currency

    def row(key: Key, g: dict[str, object]) -> ProductPayout:
        deductions: dict[str, Decimal] = g["deductions"]  # type: ignore[assignment]
        gross, other = g["gross"], g["other"]
        net = gross + sum(deductions.values(), Decimal(0)) + other  # type: ignore[operator]
        pkey, pname, design = products.get(key[0], (None, None, None)) if key[0] else (None, None, None)
        return ProductPayout(
            product_id=key[0], product_key=pkey, product_name=pname, design_no=design, channel_sku=key[1],
            mapped=key[0] is not None, units=_units(g["units"]), gross=_money(gross, c),  # type: ignore[arg-type]
            deductions={h: _money(deductions.get(h, Decimal(0)), c) for h in headings}, other=_money(other, c),  # type: ignore[arg-type]
            net=_money(net, c),
        )

    def order(item: tuple[Key, dict[str, object]]) -> tuple[int, str]:
        (pid, sku), _ = item
        if pid:
            return (0, products.get(pid, ("",))[0] or "")
        return (1, sku) if sku else (2, "")

    rows = [row(k, g) for k, g in sorted(groups.items(), key=order)]
    total: dict[str, object] = {"units": Decimal(0), "gross": Decimal(0), "other": Decimal(0), "deductions": defaultdict(Decimal)}
    for g in groups.values():
        total["units"] = total["units"] + g["units"]  # type: ignore[operator]
        total["gross"] = total["gross"] + g["gross"]  # type: ignore[operator]
        total["other"] = total["other"] + g["other"]  # type: ignore[operator]
        for h, v in g["deductions"].items():  # type: ignore[attr-defined]
            total["deductions"][h] += v  # type: ignore[index]
    names = _user_names(uow, {s.uploaded_by} if s.uploaded_by else set())
    totals = row((None, None), total).model_copy(update={"mapped": False})
    return SettlementReport(settlement=_read(s, names), deduction_headings=headings, rows=rows, totals=totals)


def template_csv() -> bytes:
    """The generic template (Pepperfry, the website): one row per amount."""
    return write_csv(list(parsers.GENERIC_COLUMNS), [])


def file_access(uow: UnitOfWork, obj: object) -> bool | None:
    """A settlement's source file is readable by whoever may read settlements."""
    file_id = getattr(obj, "id", None)
    used = uow.session.scalar(select(func.count(MarketplaceSettlement.id)).where(
        MarketplaceSettlement.company_id == uow.actor.company_id, MarketplaceSettlement.source_file_id == file_id))
    if not used:
        return None
    return uow.actor.can(READ)


# ---- pull from the platform (Amazon, Live) ------------------------------------------------------------------------
#: reports downloaded per fetch (Amazon allows a burst of 15 report-document calls)
FETCH_LIMIT = 10


def report_file_name(report_id: str) -> str:
    return f"amazon-settlement-{report_id}.txt"


def fetch_settlements(uow: UnitOfWork, channel_id: uuid.UUID, *, client: httpx.Client | None = None) -> SettlementFetchResult:
    """List Amazon's settlement reports, download the new ones and import each once (Live Amazon channels only)."""
    from app.modules.marketplaces.adapters import AdapterError
    from app.modules.marketplaces.amazon import AmazonAdapter
    from app.platform.files import service as files

    uow.actor.require(IMPORT)
    ch = _channel(uow, channel_id)
    if ch.kind != "amazon":
        raise Conflict("Settlement reports are pulled from Amazon only; upload this channel's report file instead",
                       code="settlement_pull_unsupported")
    if ch.mode != "live":
        raise Conflict("Fetching settlements needs the channel in Live mode with the Amazon credentials set on the server; "
                       "in Demo, upload the settlement report file instead", code="demo_mode")
    try:
        adapter = AmazonAdapter(client)
        refs = adapter.list_settlement_reports()
    except AdapterError as exc:
        raise ServiceUnavailable(str(exc), code="marketplace_unavailable") from None
    known = set(uow.session.scalars(select(MarketplaceSettlement.source_file_name).where(
        MarketplaceSettlement.company_id == uow.actor.company_id, MarketplaceSettlement.channel_id == ch.id,
        MarketplaceSettlement.source_file_name.in_([report_file_name(r.report_id) for r in refs])))) if refs else set()
    reports: list[FetchedReport] = []
    pending = [r for r in refs if report_file_name(r.report_id) not in known]
    for ref in refs:
        if report_file_name(ref.report_id) in known:
            reports.append(FetchedReport(report_id=ref.report_id, outcome="skipped", reason="Already imported"))
    for ref in pending[:FETCH_LIMIT]:
        try:
            data = adapter.download_report(ref.document_id)
        except AdapterError as exc:
            reports.append(FetchedReport(report_id=ref.report_id, outcome="failed", reason=str(exc)[:300]))
            continue
        stored = files.store_generated(uow, data, filename=report_file_name(ref.report_id), purpose="import")
        try:
            settlement = import_settlement(uow, ch.id, SettlementImport(file_id=stored.id, parser="amazon"))
        except Conflict as exc:
            reports.append(FetchedReport(report_id=ref.report_id, outcome="skipped",
                                         reason="The same file was already imported" if exc.code == "settlement_already_imported" else exc.detail))
            continue
        except ValidationFailed as exc:
            reports.append(FetchedReport(report_id=ref.report_id, outcome="failed", reason=exc.detail[:300]))
            continue
        reports.append(FetchedReport(
            report_id=ref.report_id, outcome="imported", settlement_id=settlement.id, period_from=settlement.period_from,
            period_to=settlement.period_to, net=_money(settlement.net_amount, settlement.currency),
        ))
    count = {k: sum(1 for r in reports if r.outcome == k) for k in ("imported", "skipped", "failed")}
    uow.audit("marketplaces.settlement.fetched", resource_type="marketplaces.channel", resource_id=ch.id, resource_label=ch.code,
              details={**count, "listed": len(refs)})
    return SettlementFetchResult(channel_id=ch.id, imported=count["imported"], skipped=count["skipped"], failed=count["failed"],
                                 reports=reports, more_available=len(pending) > FETCH_LIMIT)
