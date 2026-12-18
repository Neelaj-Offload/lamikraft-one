"""Stock by stage and boards at a vendor (December scope L3).

**Stock by stage** (``GET /inventory/stock-by-stage``): every stock-bearing balance, per product and location, put in one
of three stages and one location group.

| Stage | What | Where |
|---|---|---|
| board | raw-material items (sheets, ``item_class = raw_material``) | any stock-bearing location except WIP |
| wip | anything in a warehouse's WIP location (issued to a work order, not yet consumed) | WIP locations |
| finished | finished items (``item_class = finished``), with their stock category (inventory, sample, exhibition, online) | any stock-bearing location except WIP |

The factory's open orders (purchase-order lines still to come in for finished products, the same provider as stock by
category) are listed separately as **on order** with the WIP stage: they are not stock yet. The ``production`` location
is virtual (consumed goods go in, output comes out; its balance is not physical stock), so it is not a stage.

| Location group | Locations |
|---|---|
| warehouse | the warehouses' own locations (STOCK and bins, QC, rejected, WIP, SAMPLE, EXHIB, ONLINE) |
| office | an office branch's location |
| vendor | the holding location of a vendor, fabricator or job worker (company-owned stock at e.g. a CNC shop) |
| customer | the holding location of a customer (returnable samples out with them) |
| in_transit | goods between warehouses |

Warehouse locations follow the actor's warehouse scope (``inventory.stock.read``); holdings, offices and transit are
company locations visible to every stock reader.

**Boards at a vendor** (``GET /inventory/vendor-boards``): for each vendor holding, per raw-material product, from the
ledger (postings that were reversed, and their reversals, are left out): **sent** = movements into the holding (job-work
and other returnable challans issued to the vendor), **converted** = movements from the holding to production (job-work
conversions recorded against a receipt), **returned** = movements from the holding back to a warehouse (Return
challans), **remaining** = the balance at the holding now.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import ColumnElement, and_, case, exists, func, literal, or_, select
from sqlalchemy.dialects.postgresql import array
from sqlalchemy.orm import aliased

from app.core.http.pagination import MAX_LIMIT
from app.core.money import DecimalStr
from app.core.text import LIKE_ESCAPE, contains_pattern, tokens
from app.modules.catalogue.models import Product
from app.modules.inventory.categories import _ON_ORDER
from app.modules.inventory.enums import LocationType
from app.modules.inventory.models import Location, StockBalance, StockMovement, StockPosting, Warehouse
from app.modules.inventory.policies import warehouse_clause
from app.modules.parties.models import Party
from app.platform.service import query
from app.platform.uow import UnitOfWork

READ = "inventory.stock.read"
Stage = Literal["board", "wip", "finished"]
LocationGroup = Literal["warehouse", "office", "vendor", "customer", "in_transit"]
STAGES: tuple[Stage, ...] = ("board", "wip", "finished")
#: party roles that make a holding "a vendor holding stock" (else a customer holding samples)
VENDOR_ROLES = ("vendor", "fabricator", "job_worker")
ON_ORDER_LIMIT = 200


class StageFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Stage | None = None
    location_group: LocationGroup | None = None
    warehouse_id: uuid.UUID | None = None
    #: the party holding the stock (a vendor's or customer's holding location)
    party_id: uuid.UUID | None = None
    q: Annotated[str, StringConstraints(max_length=200)] | None = None
    design: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None


class StageRow(BaseModel):
    product_id: uuid.UUID
    product_key: str
    product_name: str
    design_no: str | None
    decor_no: str | None
    item_class: str
    uom: str | None
    stage: Stage
    location_id: uuid.UUID
    location_code: str
    location_name: str
    location_type: str
    location_group: LocationGroup
    #: finished goods in a warehouse: inventory, sample, exhibition or online
    stock_category: str | None
    warehouse_id: uuid.UUID | None
    warehouse_code: str | None
    warehouse_name: str | None
    #: the vendor or customer holding the stock
    party_id: uuid.UUID | None
    party_name: str | None
    quantity: DecimalStr


class StageOnOrder(BaseModel):
    """Finished goods the factory still has to deliver (open purchase-order lines), per product and warehouse."""

    product_id: uuid.UUID
    product_key: str
    product_name: str
    design_no: str | None
    uom: str | None
    warehouse_id: uuid.UUID | None
    warehouse_code: str | None
    warehouse_name: str | None
    quantity: DecimalStr


class StageTotal(BaseModel):
    #: product x location rows in the stage (for the same filters, any stage)
    rows: int
    #: quantity per unit; units are never added together (sheets and pieces stay apart)
    quantity_by_unit: dict[str, DecimalStr]


class StockByStage(BaseModel):
    items: list[StageRow]
    total: int
    limit: int
    offset: int
    totals: dict[str, StageTotal]
    #: the factory's open orders, shown with the WIP stage (only when the filters allow warehouse stock)
    on_order: list[StageOnOrder]
    on_order_total: int


def _plain(value: Decimal | int | None) -> Decimal:
    d = Decimal(value or 0)
    return d.quantize(Decimal(1)) if d == d.to_integral_value() else d.normalize()


def _vendor_roles() -> ColumnElement[bool]:
    return Party.roles.overlap(array(list(VENDOR_ROLES)))


def _expressions() -> tuple[ColumnElement[str], ColumnElement[str]]:
    P, L = Product, Location
    stage = case(
        (L.location_type == LocationType.WIP.value, literal("wip")),
        (P.item_class == "raw_material", literal("board")),
        (P.item_class == "finished", literal("finished")),
        else_=None,
    )
    group = case(
        (L.warehouse_id.is_not(None), literal("warehouse")),
        (L.location_type == LocationType.OFFICE.value, literal("office")),
        (L.location_type == LocationType.IN_TRANSIT.value, literal("in_transit")),
        (and_(L.location_type == LocationType.EXTERNAL_HOLDING.value, _vendor_roles()), literal("vendor")),
        (L.location_type == LocationType.EXTERNAL_HOLDING.value, literal("customer")),
        else_=None,
    )
    return stage, group


def _conditions(
    uow: UnitOfWork,
    f: StageFilters,
    stage: ColumnElement[str],
    group: ColumnElement[str],
    *,
    with_stage: bool = True,
) -> list[ColumnElement[bool]]:
    P, L, B = Product, Location, StockBalance
    visible = select(Warehouse.id).where(warehouse_clause(uow, READ))
    conds: list[ColumnElement[bool]] = [
        B.company_id == uow.actor.company_id,
        L.is_stock_bearing.is_(True),
        B.quantity != 0,
        stage.is_not(None),
        group.is_not(None),
        or_(L.warehouse_id.is_(None), L.warehouse_id.in_(visible)),
    ]
    if with_stage and f.stage:
        conds.append(stage == f.stage)
    if f.location_group:
        conds.append(group == f.location_group)
    if f.warehouse_id:
        conds.append(L.warehouse_id == f.warehouse_id)
    if f.party_id:
        conds.append(L.party_id == f.party_id)
    if f.design:
        conds.append(P.design_no == f.design.strip().upper())
    if f.q:
        conds.extend(_product_text(f.q))
    return conds


def _product_text(q: str) -> list[ColumnElement[bool]]:
    P = Product
    out: list[ColumnElement[bool]] = []
    for tok in tokens(q):
        pattern = contains_pattern(tok)
        out.append(
            or_(
                P.product_key.ilike(pattern, escape=LIKE_ESCAPE),
                P.product_name.ilike(pattern, escape=LIKE_ESCAPE),
                P.decor_no.ilike(pattern, escape=LIKE_ESCAPE),
                P.design_no.ilike(pattern, escape=LIKE_ESCAPE),
            )
        )
    return out


def _joined(stmt):  # type: ignore[no-untyped-def]
    P, L, W, B = Product, Location, Warehouse, StockBalance
    return (
        stmt.select_from(B)
        .join(L, and_(L.id == B.location_id, L.company_id == B.company_id))
        .join(P, and_(P.id == B.product_id, P.company_id == B.company_id))
        .outerjoin(W, and_(W.id == L.warehouse_id, W.company_id == L.company_id))
        .outerjoin(Party, and_(Party.id == L.party_id, Party.company_id == L.company_id))
    )


@query(READ)
def stock_by_stage(
    uow: UnitOfWork, filters: StageFilters, *, limit: int = 50, offset: int = 0
) -> StockByStage:
    P, L, W, B = Product, Location, Warehouse, StockBalance
    stage, group = _expressions()
    qty = func.sum(B.quantity)
    base = (
        _joined(
            select(
                P.id,
                P.product_key,
                P.product_name,
                P.design_no,
                P.decor_no,
                P.item_class,
                func.coalesce(P.stock_uom_code, P.unit_of_sale).label("uom"),
                stage.label("stage"),
                L.id,
                L.code,
                L.name,
                L.location_type,
                group.label("grp"),
                L.stock_category,
                W.id,
                W.code,
                W.name,
                Party.id,
                Party.display_name,
                qty.label("qty"),
            )
        )
        .where(*_conditions(uow, filters, stage, group))
        .group_by(
            P.id,
            P.product_key,
            P.product_name,
            P.design_no,
            P.decor_no,
            P.item_class,
            P.stock_uom_code,
            P.unit_of_sale,
            L.id,
            L.code,
            L.name,
            L.location_type,
            L.stock_category,
            L.warehouse_id,
            L.party_id,
            W.id,
            W.code,
            W.name,
            Party.id,
            Party.display_name,
            Party.roles,
        )
        .having(qty != 0)
    )
    total = uow.session.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = uow.session.execute(
        base.order_by(P.product_key, W.code.nulls_last(), L.code, L.id)
        .limit(max(1, min(limit, MAX_LIMIT)))
        .offset(max(0, offset))
    ).all()
    items = [
        StageRow(
            product_id=r[0],
            product_key=r[1],
            product_name=r[2],
            design_no=r[3],
            decor_no=r[4],
            item_class=r[5],
            uom=r[6],
            stage=r[7],
            location_id=r[8],
            location_code=r[9],
            location_name=r[10],
            location_type=r[11],
            location_group=r[12],
            stock_category=r[13] if r[7] == "finished" else None,
            warehouse_id=r[14],
            warehouse_code=r[15],
            warehouse_name=r[16],
            party_id=r[17],
            party_name=r[18],
            quantity=_plain(r[19]),
        )
        for r in rows
    ]
    on_order, on_order_total = _on_order(uow, filters)
    return StockByStage(
        items=items,
        total=int(total),
        limit=limit,
        offset=offset,
        totals=_totals(uow, filters),
        on_order=on_order,
        on_order_total=on_order_total,
    )


def _totals(uow: UnitOfWork, filters: StageFilters) -> dict[str, StageTotal]:
    P, L, B = Product, Location, StockBalance
    stage, group = _expressions()
    per_row = (
        _joined(
            select(
                stage.label("stage"),
                func.coalesce(P.stock_uom_code, P.unit_of_sale, "").label("uom"),
                func.sum(B.quantity).label("qty"),
            )
        )
        .where(*_conditions(uow, filters, stage, group, with_stage=False))
        .group_by(stage, P.id, L.id, P.stock_uom_code, P.unit_of_sale)
        .having(func.sum(B.quantity) != 0)
        .subquery()
    )
    out = {s: StageTotal(rows=0, quantity_by_unit={}) for s in STAGES}
    rows = uow.session.execute(
        select(per_row.c.stage, per_row.c.uom, func.count(), func.sum(per_row.c.qty)).group_by(
            per_row.c.stage, per_row.c.uom
        )
    ).all()
    for st, uom, count, total in rows:
        entry = out[st]
        entry.rows += int(count)
        entry.quantity_by_unit[uom or "units"] = _plain(total)
    return out


def _on_order(uow: UnitOfWork, f: StageFilters, *, limit: int | None = ON_ORDER_LIMIT) -> tuple[list[StageOnOrder], int]:
    """Factory orders still to come in, for the same product filters (never for a vendor, customer or office view)."""
    if (
        (f.stage not in (None, "wip"))
        or f.location_group not in (None, "warehouse")
        or f.party_id
        or not _ON_ORDER
    ):
        return [], 0
    P = Product
    conds: list[ColumnElement[bool]] = [P.company_id == uow.actor.company_id, P.item_class == "finished"]
    if f.design:
        conds.append(P.design_no == f.design.strip().upper())
    if f.q:
        conds.extend(_product_text(f.q))
    products = {
        r[0]: r
        for r in uow.session.execute(
            select(
                P.id,
                P.product_key,
                P.product_name,
                P.design_no,
                func.coalesce(P.stock_uom_code, P.unit_of_sale),
            ).where(*conds)
        ).all()
    }
    if not products:
        return [], 0
    merged: dict[tuple[uuid.UUID, uuid.UUID | None], Decimal] = {}
    for provider in _ON_ORDER:
        for key, value in provider(uow, list(products)).items():
            merged[key] = merged.get(key, Decimal(0)) + value
    visible = set(uow.session.scalars(select(Warehouse.id).where(warehouse_clause(uow, READ))))
    warehouses = (
        {w.id: w for w in uow.session.scalars(select(Warehouse).where(Warehouse.id.in_(visible)))}
        if visible
        else {}
    )
    rows: list[StageOnOrder] = []
    for (product_id, warehouse_id), value in merged.items():
        if value <= 0 or product_id not in products:
            continue
        if warehouse_id is not None and warehouse_id not in visible:
            continue
        if f.warehouse_id and warehouse_id != f.warehouse_id:
            continue
        p = products[product_id]
        wh = warehouses.get(warehouse_id) if warehouse_id else None
        rows.append(
            StageOnOrder(
                product_id=product_id,
                product_key=p[1],
                product_name=p[2],
                design_no=p[3],
                uom=p[4],
                warehouse_id=warehouse_id,
                warehouse_code=wh.code if wh else None,
                warehouse_name=wh.name if wh else None,
                quantity=_plain(value),
            )
        )
    rows.sort(key=lambda r: (r.product_key, r.warehouse_code or ""))
    return (rows if limit is None else rows[:limit]), len(rows)


# ---- boards at a vendor -----------------------------------------------------------------------------------------------
STAGE_LABEL = {"board": "Board", "wip": "Work in progress", "finished": "Finished"}
GROUP_LABEL = {"warehouse": "Warehouse", "office": "Office", "vendor": "At a vendor", "customer": "With a customer",
               "in_transit": "In transit"}
REPORT_HEADERS = ("Stage", "Product code", "Product", "Design no", "Decor no", "Quantity", "Unit", "Held at",
                  "Warehouse", "Location", "Held by", "Stock category")


@query(READ)
def export_csv(uow: UnitOfWork, filters: StageFilters) -> tuple[str, bytes]:
    """The stock report (meeting of 2026-12-08: "stock report … generate karne ka option", as in Infinique): every row
    of stock by stage for the filters, boards then work in progress then finished goods, followed by the factory's open
    orders as "On order". One row per product and location; units are never added together. Formula-inert CSV."""
    from app.core.csv_safe import write_csv
    from app.modules.procurement.common import business_date

    rows: list[StageRow] = []
    offset = 0
    while True:
        page = stock_by_stage(uow, filters, limit=MAX_LIMIT, offset=offset)
        rows.extend(page.items)
        offset += MAX_LIMIT
        if offset >= page.total:
            break
    order = {stage: i for i, stage in enumerate(STAGES)}
    rows.sort(key=lambda r: (order[r.stage], r.product_key, r.location_group, r.location_code))
    on_order, _total = _on_order(uow, filters, limit=None)
    out: list[list[str]] = [
        [STAGE_LABEL[r.stage], r.product_key, r.product_name, r.design_no or "", r.decor_no or "", str(r.quantity),
         r.uom or "", GROUP_LABEL[r.location_group], r.warehouse_name or "", f"{r.location_code} {r.location_name}",
         r.party_name or "", r.stock_category or ""]
        for r in rows
    ]
    out += [["On order (factory)", o.product_key, o.product_name, o.design_no or "", "", str(o.quantity), o.uom or "",
             "Warehouse", o.warehouse_name or "", "", "", ""] for o in on_order]
    return f"stock-report-{business_date(uow).isoformat()}.csv", write_csv(REPORT_HEADERS, out)


class VendorBoardRow(BaseModel):
    product_id: uuid.UUID
    product_key: str
    product_name: str
    uom: str
    sent: DecimalStr
    converted: DecimalStr
    returned: DecimalStr
    remaining: DecimalStr


class VendorBoards(BaseModel):
    party_id: uuid.UUID
    party_number: str
    party_name: str
    roles: list[str]
    location_id: uuid.UUID
    location_code: str
    rows: list[VendorBoardRow]


class VendorBoardsReport(BaseModel):
    vendors: list[VendorBoards]


def _holdings(uow: UnitOfWork, party_id: uuid.UUID | None) -> list[tuple[Location, Party]]:
    conds: list[ColumnElement[bool]] = [
        Location.company_id == uow.actor.company_id,
        Location.location_type == LocationType.EXTERNAL_HOLDING.value,
    ]
    if party_id:
        conds.append(Location.party_id == party_id)
    else:
        conds.append(_vendor_roles())
    rows = uow.session.execute(
        select(Location, Party)
        .join(Party, and_(Party.id == Location.party_id, Party.company_id == Location.company_id))
        .where(*conds)
        .order_by(Party.display_name, Party.party_number)
    ).all()
    return [(r[0], r[1]) for r in rows]


@query(READ)
def vendor_boards(uow: UnitOfWork, party_id: uuid.UUID | None = None) -> VendorBoardsReport:
    """Boards (raw-material items) sent to each vendor holding, converted, returned and still there, from the ledger."""
    holdings = _holdings(uow, party_id)
    if not holdings:
        return VendorBoardsReport(vendors=[])
    ids = [loc.id for loc, _ in holdings]
    flows = _flows(uow, ids)
    balances = _balances(uow, ids)
    products = _products(uow, {pid for (_, pid) in [*flows, *balances]})
    vendors: list[VendorBoards] = []
    for loc, party in holdings:
        keys = sorted(
            {pid for (lid, pid) in [*flows, *balances] if lid == loc.id and pid in products},
            key=lambda pid: products[pid][0],
        )
        rows = []
        for pid in keys:
            f = flows.get((loc.id, pid), {})
            rows.append(
                VendorBoardRow(
                    product_id=pid,
                    product_key=products[pid][0],
                    product_name=products[pid][1],
                    uom=products[pid][2],
                    sent=_plain(f.get("sent")),
                    converted=_plain(f.get("converted")),
                    returned=_plain(f.get("returned")),
                    remaining=_plain(balances.get((loc.id, pid))),
                )
            )
        if rows or party_id:
            vendors.append(
                VendorBoards(
                    party_id=party.id,
                    party_number=party.party_number,
                    party_name=party.display_name,
                    roles=list(party.roles),
                    location_id=loc.id,
                    location_code=loc.code,
                    rows=rows,
                )
            )
    return VendorBoardsReport(vendors=vendors)


def _flows(
    uow: UnitOfWork, holding_ids: Sequence[uuid.UUID]
) -> dict[tuple[uuid.UUID, uuid.UUID], dict[str, Decimal]]:
    M, S = StockMovement, StockPosting
    To = aliased(Location)
    Reversal = aliased(StockPosting)
    reversed_ = exists(select(Reversal.id).where(Reversal.reverses_posting_id == S.id))
    live = and_(S.reverses_posting_id.is_(None), ~reversed_)
    base = (
        select(
            M.from_location_id, M.to_location_id, M.product_id, To.location_type, To.warehouse_id, M.quantity
        )
        .join(S, and_(S.id == M.posting_id, S.company_id == M.company_id))
        .join(To, and_(To.id == M.to_location_id, To.company_id == M.company_id))
        .join(Product, and_(Product.id == M.product_id, Product.company_id == M.company_id))
        .where(
            M.company_id == uow.actor.company_id,
            Product.item_class == "raw_material",
            live,
            or_(M.to_location_id.in_(holding_ids), M.from_location_id.in_(holding_ids)),
        )
    )
    out: dict[tuple[uuid.UUID, uuid.UUID], dict[str, Decimal]] = {}
    held = set(holding_ids)
    for frm, to, product_id, to_type, to_warehouse, qty in uow.session.execute(base):
        if to in held:
            bucket = out.setdefault((to, product_id), {})
            bucket["sent"] = bucket.get("sent", Decimal(0)) + Decimal(qty)
        if frm in held:
            bucket = out.setdefault((frm, product_id), {})
            kind = (
                "converted"
                if to_type == LocationType.PRODUCTION.value
                else ("returned" if to_warehouse is not None else None)
            )
            if kind:
                bucket[kind] = bucket.get(kind, Decimal(0)) + Decimal(qty)
    return out


def _balances(
    uow: UnitOfWork, holding_ids: Sequence[uuid.UUID]
) -> dict[tuple[uuid.UUID, uuid.UUID], Decimal]:
    B = StockBalance
    rows = uow.session.execute(
        select(B.location_id, B.product_id, func.sum(B.quantity))
        .join(Product, and_(Product.id == B.product_id, Product.company_id == B.company_id))
        .where(
            B.company_id == uow.actor.company_id,
            B.location_id.in_(holding_ids),
            Product.item_class == "raw_material",
        )
        .group_by(B.location_id, B.product_id)
    ).all()
    return {(r[0], r[1]): Decimal(r[2]) for r in rows if r[2]}


def _products(uow: UnitOfWork, ids: set[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str, str]]:
    if not ids:
        return {}
    rows = uow.session.execute(
        select(
            Product.id,
            Product.product_key,
            Product.product_name,
            func.coalesce(Product.stock_uom_code, Product.unit_of_sale, ""),
        ).where(Product.company_id == uow.actor.company_id, Product.id.in_(ids))
    ).all()
    return {r[0]: (r[1], r[2], r[3]) for r in rows}
