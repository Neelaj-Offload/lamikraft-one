"""``lk import marketplace-catalogue``: the master catalogue, the Amazon / Flipkart / website listings, their sets
and the Kolkata opening stock, from the owner's four files (spec 2026-12-14; re-runnable; dry run by default).

    lk import marketplace-catalogue --master CATALOGUE.xlsx --amazon REPORT.txt --flipkart LISTINGS.xls \\
        --website EXPORT.xlsx --as EMAIL [--company KEY] [--warehouse KOL] [--review OUT.xlsx] [--apply]

Matching lives in ``app/modules/marketplaces/catalogue_match.py``. Products are created by key and never
overwritten; listings are created by channel + SKU (an existing one keeps its product and only gets its external
id and stock flag brought in line). The opening stock becomes one batch for the warehouse, submitted for a second
person's approval; it is created once (the batch remembers the files it came from).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.cli import CliError, arg, command, out
from app.cli.commands.migration import cli_actor, company_id_for

ORIGIN_REF = "marketplace-catalogue"


class _Rollback(Exception):
    def __init__(self, report: dict[str, Any]) -> None:
        self.report = report


# ---- file readers ---------------------------------------------------------------------------------------------------
def read_master(path: Path) -> list[dict[str, Any]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if "SKU Master" not in wb.sheetnames:
        raise CliError(f"{path.name} has no 'SKU Master' sheet")
    rows = list(wb["SKU Master"].iter_rows(values_only=True))
    head = next((i for i, r in enumerate(rows) if "SKU / Item" in [str(c).strip() if c else "" for c in r]), None)
    if head is None:
        raise CliError("the SKU Master sheet has no 'SKU / Item' header")
    cols = {str(c).strip(): i for i, c in enumerate(rows[head]) if c}
    need = ["Catalogue", "Category", "Design No", "Decor No", "Thickness (mm)", "Size as printed (mm)", "SKU / Item"]
    if missing := [c for c in need if c not in cols]:
        raise CliError(f"SKU Master is missing columns: {', '.join(missing)}")
    names = ["catalogue", "category", "design", "decor", "thickness", "size", "sku"]
    return [{n: r[cols[c]] for n, c in zip(names, need, strict=True)} for r in rows[head + 1:]
            if r[cols["SKU / Item"]]]


def read_amazon(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if rows and "seller-sku" not in rows[0]:
        raise CliError(f"{path.name} is not an Amazon All Listings report (no seller-sku column)")
    return rows


def read_flipkart(path: Path) -> list[dict[str, Any]]:
    import xlrd

    sheet = xlrd.open_workbook(str(path)).sheet_by_index(0)
    head = [str(v).strip() for v in sheet.row_values(0)]
    if "Seller SKU Id" not in head:
        raise CliError(f"{path.name} is not a Flipkart listings export (no 'Seller SKU Id' column)")
    # row 2 holds Flipkart's column descriptions; data starts on row 3
    return [dict(zip(head, (str(v) for v in sheet.row_values(i)), strict=False)) for i in range(2, sheet.nrows)]


def read_website(path: Path) -> list[dict[str, Any]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if "Variants" not in wb.sheetnames:
        raise CliError(f"{path.name} has no 'Variants' sheet")
    rows = list(wb["Variants"].iter_rows(values_only=True))
    cols = {str(c).strip(): i for i, c in enumerate(rows[0]) if c}
    return [{"name": r[cols["Product name"]], "psku": r[cols["Product SKU"]], "vsku": r[cols["Variant SKU"]],
             "colour": r[cols["Colour"]]} for r in rows[1:]]


def read_catalogue_pictures(path: Path) -> list[dict[str, Any]]:
    """The pictures embedded in the catalogue workbook's Domestic and International sheets, with the row each sits
    on: ``slot`` is ``picture`` (column "Picture") or ``picture2`` ("Picture 2 (coaster / layout)")."""
    import openpyxl

    wb = openpyxl.load_workbook(path)  # not read-only: embedded images are only loaded in full mode
    out: list[dict[str, Any]] = []
    for name in ("Domestic Catalogue", "International Catalogue"):
        if name not in wb.sheetnames:
            continue
        ws = wb[name]
        head = next((r for r in range(1, 15) if any(ws.cell(r, c).value == "SKU / Item" for c in range(1, 15))), None)
        if head is None:
            continue
        cols = {str(ws.cell(head, c).value).strip(): c for c in range(1, ws.max_column + 1) if ws.cell(head, c).value}
        slots = {cols.get("Picture"): "picture"}
        second = next((c for h, c in cols.items() if h.startswith("Picture 2")), None)
        if second:
            slots[second] = "picture2"
        for image in ws._images:
            row, col = image.anchor._from.row + 1, image.anchor._from.col + 1
            if col not in slots or row <= head:
                continue
            fmt = (getattr(image, "format", None) or "png").lower()
            out.append({"sheet": name, "row": row, "slot": slots[col], "data": image._data(),
                        "ext": "jpg" if fmt in ("jpeg", "jpg") else fmt,
                        "catalogue": name.split()[0], "category": ws.cell(row, cols["Category"]).value,
                        "design": ws.cell(row, cols["Design No"]).value, "decor": ws.cell(row, cols["Decor No"]).value,
                        "sku": ws.cell(row, cols["SKU / Item"]).value})
    return out


def read_website_images(path: Path) -> list[dict[str, Any]]:
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if "All images" not in wb.sheetnames:
        return []
    rows = list(wb["All images"].iter_rows(values_only=True))
    cols = {str(c).strip(): i for i, c in enumerate(rows[0]) if c}
    return [{"vsku": r[cols["Variant SKU"]], "type": r[cols["Image type"]], "position": r[cols["Position"]],
             "link": r[cols["Link"]], "on_server": r[cols["On server"]]} for r in rows[1:]]


def _digest(*paths: Path) -> str:
    h = hashlib.sha256()
    for p in paths:
        h.update(p.read_bytes())
    return h.hexdigest()


# ---- apply ----------------------------------------------------------------------------------------------------------
def apply_plan(uow: Any, plan: Any, *, warehouse_code: str, digest: str,
               pictures: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    from sqlalchemy import select

    from app.modules.catalogue import service as catalogue
    from app.modules.catalogue.models import Product
    from app.modules.catalogue.schemas import CategoryCreate, ProductCreate, ProductOrigin, SpecificationIn
    from app.modules.catalogue.sets import replace_set_components
    from app.modules.inventory.documents import create_opening_batch, submit_opening_batch
    from app.modules.inventory.models import OpeningBatch, Warehouse
    from app.modules.inventory.schemas import OpeningBatchCreate, OpeningLineIn, Versioned
    from app.modules.marketplaces import service as mp
    from app.modules.marketplaces.models import MarketplaceChannel, MarketplaceListing

    report: dict[str, Any] = {"categories": [], "products_created": 0, "products_existing": 0, "sets_updated": 0,
                              "listings_created": 0, "listings_updated": 0, "listings_unchanged": 0,
                              "opening_lines": 0, "opening_batch": None, "images_queued": 0, "pictures_queued": 0, "problems": list(plan.problems)}
    cid = uow.actor.company_id
    # a company provisioned without the demo seed has no units yet; opening lines need pcs (idempotent)
    from app.platform.org.reference import ensure_default_uoms

    report["units_created"] = ensure_default_uoms(uow)
    warehouse = uow.session.scalars(select(Warehouse).where(Warehouse.company_id == cid,
                                                            Warehouse.code == warehouse_code)).first()
    if warehouse is None:
        raise CliError(f"no warehouse {warehouse_code}", hint="add it under Operations › Warehouses")

    categories: dict[str, Any] = {}
    for name in sorted({p.category for p in plan.products.values()}):
        cat = catalogue.find_category(uow, name)
        if cat is None:
            cat = catalogue.create_category(uow, CategoryCreate(name=name, origin="import"))
            report["categories"].append(name)
        categories[name] = cat.id

    existing = dict(uow.session.execute(select(Product.product_key, Product.id).where(
        Product.company_id == cid, Product.product_key.in_(list(plan.products)))).all())
    ids: dict[str, Any] = {}
    # parts before the sets that use them
    for p in sorted(plan.products.values(), key=lambda p: p.item_class == "set"):
        if p.key in existing:
            ids[p.key] = existing[p.key]
            report["products_existing"] += 1
            continue
        spec = None
        if p.width_mm or p.length_mm or p.thickness:
            spec = SpecificationIn(width_mm=f"{p.width_mm}" if p.width_mm else None,
                                   length_mm=f"{p.length_mm}" if p.length_mm else None,
                                   height_mm=f"{p.height_mm}" if p.height_mm else None,
                                   thickness_mm=p.thickness if p.thickness and _is_num(p.thickness) else None,
                                   thickness_text=None if not p.thickness or _is_num(p.thickness) else p.thickness)
        result = catalogue.create_product(uow, ProductCreate(
            product_key=p.key, display_sku=p.display_sku or p.key, product_name=p.name[:300],
            category_id=categories[p.category], design_no=(p.design or None) and p.design[:20],
            item_class=p.item_class, decor_no=p.decor, decor_name=p.decor_name, shape=p.shape, brand="Lamikraft",
            unit_of_sale="set" if p.item_class == "set" else "pcs",
            stock_uom_code="set" if p.item_class == "set" else "pcs",
            is_stock_tracked=p.item_class != "set", specification=spec,
            origin=ProductOrigin.IMPORT, origin_ref=f"{ORIGIN_REF}:{p.source}",
        ))
        ids[p.key] = result.product.id
        report["products_created"] += 1
    for p in plan.products.values():
        if p.item_class == "set" and replace_set_components(uow, ids[p.key], [(ids[k], q) for k, q in p.parts]):
            report["sets_updated"] += 1

    mp.ensure_default_channels(uow)
    channels = {c.kind: c for c in uow.session.scalars(select(MarketplaceChannel).where(
        MarketplaceChannel.company_id == cid))}
    for ln in plan.listings:
        ch = channels.get(ln.channel)
        if ch is None:
            report["problems"].append(f"{ln.channel} {ln.sku}: no {ln.channel} channel")
            continue
        row = uow.session.scalars(select(MarketplaceListing).where(
            MarketplaceListing.channel_id == ch.id, MarketplaceListing.channel_sku == ln.sku)).first()
        if row is None:
            mp.create_listing(uow, ch.id, mp.ListingCreate(product_id=ids[ln.product_key], channel_sku=ln.sku,
                                                            external_id=ln.external_id, push_stock=ln.push_stock))
            report["listings_created"] += 1
            continue
        if row.product_id != ids[ln.product_key]:
            report["problems"].append(f"{ln.channel} {ln.sku}: already mapped to another product; left as it is")
        if row.external_id != ln.external_id or row.push_stock != ln.push_stock:
            mp.update_listing(uow, row.id, mp.ListingUpdate(expected_version=row.version, external_id=ln.external_id,
                                                            push_stock=ln.push_stock))
            report["listings_updated"] += 1
        else:
            report["listings_unchanged"] += 1

    from app.modules.catalogue.media_fetch import queue_url_images

    for key, urls in plan.images.items():
        report["images_queued"] += queue_url_images(uow, ids[key], urls)

    from app.modules.catalogue.media_fetch import queue_image_bytes

    by_picture: dict[int, list[Any]] = {}
    for key, indexes in plan.pictures.items():
        for index in indexes:
            by_picture.setdefault(index, []).append(ids[key])
    for index, product_ids in sorted(by_picture.items()):
        pic = (pictures or [])[index]
        name = " ".join(str(x).strip() for x in (pic["design"], pic["decor"]) if x) or "catalogue picture"
        report["pictures_queued"] += queue_image_bytes(
            uow, product_ids, pic["data"], file_name=f"{name} ({pic['catalogue']}).{pic['ext']}"[:255],
            alt_text=f"{name} — Lamikraft Catalogue 2026", sort_order=5)

    done = uow.session.scalar(select(OpeningBatch.number).where(
        OpeningBatch.company_id == cid, OpeningBatch.origin_ref == f"{ORIGIN_REF}:{digest[:40]}"))
    if done:
        report["opening_batch"] = f"{done} (already created from these files)"
    elif plan.opening:
        lines = [OpeningLineIn(product_id=ids[k], quantity=q, unit="pcs", source_row_ref=k[:60])
                 for k, q in sorted(plan.opening.items())]
        batch = create_opening_batch(uow, OpeningBatchCreate(
            warehouse_id=warehouse.id, lines=lines,
            notes="Opening stock from the Amazon and Flipkart listings of 14 Dec 2026 (the lower of the two "
                  "quantities per item). Replace with a physical count when one is made.",
            source_file_sha256=digest), origin_ref=f"{ORIGIN_REF}:{digest[:40]}")
        submit_opening_batch(uow, batch.id, Versioned(expected_version=batch.version))
        report["opening_batch"] = (f"{batch.number} submitted; a second person approves it at "
                                  f"/operations/inventory/opening/{batch.id}")
        report["opening_lines"] = len(lines)
    return report


def _is_num(text: str) -> bool:
    try:
        Decimal(text)
        return True
    except Exception:  # noqa: BLE001
        return False


def write_review(path: Path, plan: Any) -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Products"
    ws.append(["Key", "Name", "Category", "Kind", "Design", "Decor", "Step", "Width mm", "Length mm", "From"])
    for p in plan.products.values():
        ws.append([p.key, p.name, p.category, p.item_class, p.design, p.decor_name or p.decor, p.step,
                   p.width_mm, p.length_mm, "master" if p.source == "master" else "listing"])
    ws = wb.create_sheet("Sets")
    ws.append(["Set key", "Set name", "Part key", "Quantity"])
    for p in plan.products.values():
        for k, q in p.parts:
            ws.append([p.key, p.name, k, q])
    ws = wb.create_sheet("Listings")
    ws.append(["Channel", "SKU", "ASIN / FSN", "Product key", "Platform quantity", "Active", "Sent stock"])
    for ln in plan.listings:
        ws.append([ln.channel, ln.sku, ln.external_id, ln.product_key, ln.platform_qty, ln.active, ln.push_stock])
    ws = wb.create_sheet("Opening stock")
    ws.append(["Product key", "Name", "Quantity (Kolkata)"])
    for k, q in sorted(plan.opening.items()):
        ws.append([k, plan.products[k].name, q])
    ws = wb.create_sheet("Images")
    ws.append(["Product key", "Position", "Link"])
    for k, urls in plan.images.items():
        for i, u in enumerate(urls, start=1):
            ws.append([k, i, u])
    ws = wb.create_sheet("Catalogue pictures")
    ws.append(["Product key", "Picture number"])
    for k, idxs in plan.pictures.items():
        for i in idxs:
            ws.append([k, i + 1])
    ws = wb.create_sheet("Problems")
    ws.append(["Problem"])
    for line in plan.problems:
        ws.append([line])
    wb.save(path)


@command(
    "import",
    "marketplace-catalogue",
    help="Load the master catalogue, marketplace listings, sets and opening stock (dry run unless --apply)",
    arguments=[
        arg("--master", type=Path, required=True, help="Lamikraft Catalogue .xlsx (sheet SKU Master)"),
        arg("--amazon", type=Path, required=True, help="Amazon All Listings report (.txt)"),
        arg("--flipkart", type=Path, required=True, help="Flipkart listings export (.xls)"),
        arg("--website", type=Path, required=True, help="website products export (.xlsx, sheet Variants)"),
        arg("--as", dest="as_email", required=True, help="the operator (catalogue, marketplaces and stock rights)"),
        arg("--company", default=None, help="company key (default: the only company)"),
        arg("--warehouse", default="KOL", help="warehouse code for the opening stock (default KOL)"),
        arg("--review", type=Path, default=None, help="write the review workbook here"),
        arg("--apply", action="store_true", help="write to the database (default: dry run, nothing is saved)"),
        arg("--show", type=int, default=25, help="how many problem lines to print (default 25)"),
    ],
)
def import_marketplace_catalogue(args: argparse.Namespace) -> int | None:
    from app.modules.marketplaces.catalogue_match import build_plan
    from app.platform.authz.permissions import Scope
    from app.platform.uow import UnitOfWork
    from app.registry import get_registry

    get_registry()
    files = [args.master, args.amazon, args.flipkart, args.website]
    for f in files:
        if not f.is_file():
            raise CliError(f"no file {f}")
    pictures = read_catalogue_pictures(args.master)
    plan = build_plan(read_master(args.master), read_amazon(args.amazon), read_flipkart(args.flipkart),
                      read_website(args.website), read_website_images(args.website), pictures)
    if args.review:
        write_review(args.review, plan)
        out(f"review workbook: {args.review}")
    company_id, key = company_id_for(args.company)
    actor = cli_actor(company_id, args.as_email, "catalogue.product.create")
    for perm in ("catalogue.taxonomy.manage", "catalogue.media.manage", "marketplaces.channel.manage",
                 "inventory.opening_batch.create"):
        if not actor.is_system and not actor.can(perm, Scope.COMPANY):
            raise CliError(f"{args.as_email} lacks {perm} at company scope")
    try:
        with UnitOfWork(actor) as uow:
            report = apply_plan(uow, plan, warehouse_code=args.warehouse, digest=_digest(*files), pictures=pictures)
            if not args.apply:
                raise _Rollback(report)
    except _Rollback as rb:
        report = rb.report

    out(f"company {key}: {'applied' if args.apply else 'dry run (nothing saved; add --apply)'}")
    out(f"plan: {len(plan.products)} products ({sum(p.item_class == 'set' for p in plan.products.values())} sets), "
        f"{len(plan.listings)} listings, opening stock for {len(plan.opening)} items "
        f"({sum(plan.opening.values())} pieces)")
    out(f"units of measure created: {report['units_created']}")
    out(f"categories created: {', '.join(report['categories']) or 'none'}")
    out(f"products created: {report['products_created']}  already there: {report['products_existing']}  "
        f"sets given parts: {report['sets_updated']}")
    out(f"listings created: {report['listings_created']}  updated: {report['listings_updated']}  "
        f"unchanged: {report['listings_unchanged']}")
    out(f"images queued for the worker to fetch: {report['images_queued']} "
        f"({len(plan.images)} of {len(plan.products)} products have a photo on the website)")
    out(f"catalogue pictures queued: {report['pictures_queued']} product attachments from {len(pictures)} pictures "
        f"({len(plan.pictures)} products)")
    out(f"opening stock: {report['opening_batch'] or 'nothing to add'}")
    problems = report["problems"]
    out(f"problems: {len(problems)}")
    for line in problems[: args.show]:
        out(f"  {line}")
    if len(problems) > args.show:
        out(f"  … {len(problems) - args.show} more (see the review workbook's Problems sheet)")
    return None
