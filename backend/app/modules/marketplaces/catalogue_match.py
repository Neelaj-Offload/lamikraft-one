"""Match the master catalogue with the Amazon, Flipkart and website listings (spec 2026-12-14).

Pure: rows in (as the file readers give them), a :class:`Plan` out. No database access, so every SKU shape the
platforms use can be tested on its own. ``lk import marketplace-catalogue`` reads the files and applies the plan.

Every product is keyed ``DESIGN-DECOR-STEP`` (the catalogue's ``variant_key``) on the International size ladder:
``LAMI-CB02-4-NATURAL-42X30`` is 300×420 = International ``CB02-4`` (the Domestic sheet calls the same board
``CB02-3``), so Domestic and International rows with the same design, decor and dimensions are one product.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

Channel = Literal["amazon", "flipkart", "website"]

PN = ("PN", "Phenolic Natural")
_PN_ALIASES = {"NATURAL", "PHENOLICNATURAL", "PEHNOLICNATURAL", "PN"}
#: designs whose items carry no decor (wood frame and chalk): keyed DESIGN-STEP
_DECORLESS = re.compile(r"^(TTMBS?|ESMB|WMB)\d+$")
#: printed mats and coasters: the code in LAMI_4XBLM and the master's shape and print
_PRINTS = {
    "BL": ("35", "BANANALEAF", "Banana Leaf"),
    "BH": (None, "BLUEHIBISCUS", "Blue Hibiscus"),
    "BR": ("20", "BLUEPEONY", "Blue Peony"),
    "BP": ("20", "BLUEPEONY", "Blue Peony"),
    "OC": (None, "ORANGECOSMOS", "Orange Cosmos"),
    "RR": ("21", "REDROSE", "Red Rose"),
}
_NAMED_PRINTS = {"ALOLEAF": ("33", "ALOCASIALEAF", "Alocasia Leaf"), "ORANGEROSE": ("21", "ORANGEROSE", "Orange Rose"),
                 "REDROSE": ("21", "REDROSE", "Red Rose")}
#: clipboard paper size → CL01 size step (CL01: 160×230 A5, 230×320 A4, 240×360 foolscap)
_PAPER = {"A5": 2, "A4": 3, "FS": 4}


# ---- plan -----------------------------------------------------------------------------------------------------------
@dataclass
class ProductPlan:
    key: str
    name: str
    category: str
    item_class: Literal["finished", "set"] = "finished"
    design: str | None = None
    decor: str | None = None
    decor_name: str | None = None
    step: int | None = None
    width_mm: Decimal | None = None
    length_mm: Decimal | None = None
    height_mm: Decimal | None = None
    thickness: str | None = None
    shape: str | None = None
    source: str = "master"
    display_sku: str | None = None
    parts: list[tuple[str, Decimal]] = field(default_factory=list)


@dataclass
class ListingPlan:
    channel: Channel
    sku: str
    product_key: str
    external_id: str | None
    title: str
    platform_qty: Decimal
    active: bool
    push_stock: bool = True


@dataclass
class Plan:
    products: dict[str, ProductPlan] = field(default_factory=dict)
    listings: list[ListingPlan] = field(default_factory=list)
    opening: dict[str, Decimal] = field(default_factory=dict)
    #: image links per product key, in display order (website variant photos; a set takes one photo per part)
    images: dict[str, list[str]] = field(default_factory=dict)
    #: pictures embedded in the catalogue workbook per product key (indexes into the reader's picture list)
    pictures: dict[str, list[int]] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Part:
    """One kind of item a SKU sells; ``quantity`` of it per listing unit."""

    key: str
    quantity: Decimal
    hint: ProductPlan


# ---- small normalisers ---------------------------------------------------------------------------------------------
def decor(raw: str | None) -> tuple[str, str] | None:
    """``RC958`` → (``958``, ``RC 958``); ``PhenolicNatural`` → Phenolic Natural; ``RT 7033`` → ``RT7033``."""
    if raw is None:
        return None
    text = str(raw).strip()
    flat = re.sub(r"[\s_]", "", text).upper()
    if not flat or flat in {"-", "–"}:
        return None
    if flat in _PN_ALIASES or "PHENOLIC" in flat:
        return PN
    if m := re.fullmatch(r"(?:RC)?(\d+)[A-Z]*", flat):
        return m.group(1), f"RC {m.group(1)}"
    if m := re.fullmatch(r"RC([A-Z]+)", flat):
        return m.group(1), m.group(1)
    if m := re.fullmatch(r"RT(\d+)", flat):
        return f"RT{m.group(1)}", f"RT {m.group(1)}"
    if m := re.fullmatch(r"(\d+)/(\d+)", flat):
        return f"{m.group(1)}-{m.group(2)}", text
    if flat.startswith("PRINT:"):
        name = text.split(":", 1)[1].strip().title()
        return re.sub(r"[^A-Z0-9]", "", name.upper()), name
    return re.sub(r"[^A-Z0-9]", "", flat), text


def key_for(design: str, decor_code: str | None, step: int | None) -> str:
    design = design.upper()
    if _DECORLESS.match(design):
        return f"{design}-{step:02d}" if step is not None else design
    parts = [design, decor_code or "", str(step) if step is not None else ""]
    return re.sub(r"-{2,}", "-", "-".join(parts)).strip("-")


def dims(text: Any) -> tuple[Decimal, ...]:
    """``300×420`` / ``Mat 385×395`` / ``281×130×205`` → millimetres in printed order."""
    return tuple(Decimal(v) for v in re.findall(r"\d+(?:\.\d+)?", str(text or "").replace(",", ".")))


def _num(value: Any) -> Decimal:
    try:
        return Decimal(str(value).strip() or "0")
    except Exception:  # noqa: BLE001 — platform exports put text in number columns
        return Decimal(0)


def _title(raw: str) -> str:
    return raw.split("|")[0].strip()[:300] or raw[:300]


# ---- master ---------------------------------------------------------------------------------------------------------
def _master_product(row: dict[str, Any]) -> ProductPlan | None:
    category = str(row.get("category") or "").strip() or "Uncategorised"
    sku = str(row.get("sku") or "").strip()
    design_col = str(row.get("design") or "").strip().upper()
    d = decor(row.get("decor"))
    size = dims(row.get("size"))
    thickness = str(row.get("thickness") or "").strip() or None
    if thickness in {"–", "-"}:
        thickness = None
    if m := re.match(r"(?:(?P<dec>.+?)\s*/\s*)?Shape\s*(?P<n>\d+)(?P<rest>[^–-]*)[–-]\s*(?P<kind>Mat|Coaster)", sku, re.I):
        # placemats: "RC 407 MG / Shape 4 – Coaster", "Shape 21 Red Rose – Coaster", "Shape 24 SM 118 – Mat"
        rest = m.group("rest").strip()
        if m.group("dec"):
            d = decor(m.group("dec"))
        elif rest and re.match(r"[A-Z]{2,}\s*\d+", rest, re.I):
            d = (re.sub(r"\s", "", rest).upper(), rest)
        kind = m.group("kind").upper()
        if d is None:
            return None
        n = m.group("n")
        key = f"SHAPE{n}-{d[0]}-{kind}"
        return ProductPlan(key=key, name=f"Shape {n} {kind.title()} · {d[1]} · {'×'.join(map(str, size))} mm",
                           category=category, design=f"SHAPE{n}", decor=d[0], decor_name=d[1], shape=f"Shape {n}",
                           thickness=thickness, display_sku=key, **_wl(size))
    m = re.fullmatch(r"([A-Z]+\d+)[-_]0*(\d+)", sku.upper()) or re.fullmatch(r"([A-Z]+\d+)[-_]0*(\d+)", design_col)
    if m:
        design, step = m.group(1), int(m.group(2))
    elif re.fullmatch(r"[A-Z]+\d+", sku.upper()):
        design, step = sku.upper(), 1
    else:
        return None
    if _DECORLESS.match(design):
        d = None
    key = key_for(design, d[0] if d else None, step)
    label = f"{design}-{step:02d}" if _DECORLESS.match(design) else f"{design}-{step}"
    name = " · ".join(x for x in (f"{category.rstrip('s')} {label}", d[1] if d else None,
                                  f"{'×'.join(map(str, size))} mm" if size else None) if x)
    return ProductPlan(key=key, name=name, category=category, design=design, decor=d[0] if d else None,
                       decor_name=d[1] if d else None, step=step, thickness=thickness, display_sku=key, **_wl(size))


def _rekey(p: ProductPlan, step: int) -> ProductPlan:
    old = f"{p.design}-{p.step}"
    p.step = step
    p.key = p.display_sku = key_for(p.design or "", p.decor, step)
    p.name = p.name.replace(old, f"{p.design}-{step}", 1)
    return p


def _wl(size: tuple[Decimal, ...]) -> dict[str, Decimal | None]:
    if len(size) >= 3:
        return {"width_mm": size[0], "length_mm": size[1], "height_mm": size[2]}
    if len(size) == 2:
        return {"width_mm": size[0], "length_mm": size[1], "height_mm": None}
    return {"width_mm": None, "length_mm": None, "height_mm": None}


# ---- channel SKUs ---------------------------------------------------------------------------------------------------
class MatchContext:
    """What the master says about designs: categories, size ladders, step by dimensions."""

    def __init__(self, products: dict[str, ProductPlan]):
        self.category: dict[str, str] = {}
        self.steps: dict[str, dict[tuple[Decimal, Decimal], int]] = {}
        self.by_step: dict[tuple[str, int], ProductPlan] = {}
        for p in products.values():
            if not p.design:
                continue
            self.category.setdefault(p.design, p.category)
            if p.step is not None:
                self.by_step.setdefault((p.design, p.step), p)
                if p.width_mm and p.length_mm:
                    a, b = sorted((p.width_mm, p.length_mm))
                    self.steps.setdefault(p.design, {})[(a, b)] = p.step

    def step_from_cm(self, design: str, text: str) -> int | None:
        a, b = sorted(Decimal(v) * 10 for v in text.upper().split("X"))
        for (x, y), step in self.steps.get(design, {}).items():
            if abs(x - a) <= 10 and abs(y - b) <= 10:
                return step
        return None

    def part(self, design: str, step: int | None, decor_raw: str | None, *, cm: str | None = None,
             title: str = "", sku: str = "") -> Part:
        design = design.upper()
        d = None if _DECORLESS.match(design) else decor(decor_raw)
        key = key_for(design, d[0] if d else None, step)
        ref = self.by_step.get((design, step)) if step is not None else None
        size = (ref.width_mm, ref.length_mm) if ref and ref.width_mm else ()
        if not size and cm:
            size = tuple(sorted(Decimal(v) * 10 for v in cm.upper().split("X")))
        hint = ProductPlan(
            key=key, category=self.category.get(design, _family_category(design)), design=design,
            decor=d[0] if d else None, decor_name=d[1] if d else None, step=step, source="listing", display_sku=key,
            thickness=ref.thickness if ref else None, shape=ref.shape if ref else None,
            name=(ref.name.rsplit(" · ", 2)[0] + (f" · {d[1]}" if d else "") + (
                f" · {'×'.join(map(str, size))} mm" if size else "")) if ref else (title or sku or key),
            width_mm=size[0] if size else None, length_mm=size[1] if len(size) > 1 else None)
        return Part(key, Decimal(1), hint)


def _family_category(design: str) -> str:
    if design.startswith("CL"):
        return "Clipboards"
    if design.startswith(("SHAPE", "PRINT")):
        return "Placemats & Coasters"
    if design.startswith("TABILLO"):
        return "Tables"
    return "Uncategorised"


def _mat(shape: str | None, code: str, name: str, kind: str, qty: int, title: str) -> Part:
    design = f"SHAPE{shape}" if shape else "PRINT"
    key = f"{design}-{code}-{kind}"
    hint = ProductPlan(key=key, name=f"{'Shape ' + shape + ' ' if shape else ''}{kind.title()} · {name}",
                       category="Placemats & Coasters", design=design, decor=code, decor_name=name,
                       shape=f"Shape {shape}" if shape else None, source="listing", display_sku=key)
    return Part(key, Decimal(qty), hint)


def parse_sku(raw: str, ctx: MatchContext, title: str = "") -> tuple[list[Part], str] | tuple[None, str]:
    """A platform SKU → the parts it sells, or (None, reason)."""
    sku = raw.strip()
    s = re.sub(r"^LAMI[-_]", "", sku.upper()).replace("SHNO", "SHN")
    if s.endswith("-PARENT"):
        return None, "variation parent (never sold)"
    # Tabillo tables: ROUND_600/459_CT-018
    if m := re.fullmatch(r"(ROUND|SQUARE)_(\d+)/(.+)", s):
        key = "TABILLO-" + re.sub(r"[^A-Z0-9]+", "-", f"{m.group(1)}-{m.group(2)}-{m.group(3)}").strip("-")
        hint = ProductPlan(key=key, name=title or sku, category="Tables", design="TABILLO", source="listing",
                           shape=m.group(1).title(), display_sku=sku, width_mm=Decimal(m.group(2)),
                           length_mm=Decimal(m.group(2)))
        return [Part(key, Decimal(1), hint)], "table"
    # printed mats and coasters: 4XBLM, 6XBLC, 4XBLM_4XBLC, 6XBLCOASTERS, 6XBLM_6XBLCOASTERS
    if re.fullmatch(r"\d+X[A-Z]{2}(M|C|COASTERS)(_\d+X[A-Z]{2}(M|C|COASTERS))?", s):
        parts = []
        for qty, code, kind in re.findall(r"(\d+)X([A-Z]{2})(M|C|COASTERS)", s):
            shape, dec, name = _PRINTS.get(code, (None, code, code))
            parts.append(_mat(shape, dec, name, "MAT" if kind == "M" else "COASTER", int(qty), title))
        return parts, "printed mats"
    # shaped placemats: SHN14-RT7033-30X45-SO4, SHN02-RC407MG-PMCO-30X45-SO6, ALOLEAF-PMCO-385X395-SO4
    if m := re.fullmatch(r"(?:SHN(\d+)-([A-Z0-9]+)|(ALOLEAF|ORANGEROSE|REDROSE))-(?:(PMCO|PM)-)?\d+X\d+-SO(\d+)", s):
        n = int(m.group(5))
        if m.group(3):
            shape, code, name = _NAMED_PRINTS[m.group(3)]
        else:
            d = decor(m.group(2))
            shape, code, name = str(int(m.group(1))), d[0], d[1]  # type: ignore[index]
        parts = [_mat(shape, code, name, "MAT", n, title)]
        if m.group(4) == "PMCO":
            parts.append(_mat(shape, code, name, "COASTER", n, title))
        return parts, "placemats"
    # clipboards on the old code: CB_RC671-A4, FS_CB_RCGP, A5_RC654X2_CB, CBRC671_A5, RC13_A5_CB, CB_PHENOLICNATURAL-A4
    if re.search(r"(^|_)CB(_|$)|^CB_|^CBRC", s) or re.fullmatch(r"RC\d+_A\d_CB", s):
        paper = re.search(r"(?<![A-Z0-9])(A4|A5|FS)(?![A-Z0-9])", s.replace("_", " ").replace("-", " "))
        times = re.search(r"X(\d)", s)
        body = re.sub(r"(?<![A-Z])(A4|A5|FS)(?![A-Z0-9])|(^|_)CB(_|$)|^CB|X\d", " ", s.replace("-", "_"))
        dec = next((t for t in re.split(r"[\s_]+", body) if t), None)
        if not paper or not dec:
            return None, "clipboard SKU without a paper size or decor"
        part = ctx.part("CL01", _PAPER[paper.group(1)], dec, title=title, sku=sku)
        if times:
            return [Part(part.key, Decimal(times.group(1)), part.hint)], "clipboards"
        return [part], "clipboard"
    # sets: CB02-4_3_2-953-SO3, CL01-03-671_582-SO2, CB02-4_3-PHENOLICNATURAL-SO2, TTMBS01-04_08-SO2
    if m := re.fullmatch(r"([A-Z]+\d+)-(\d+(?:_\d+)*)(?:-([A-Z0-9]+(?:_\d+)*))?-SO(\d+)", s):
        design, steps, decs, n = m.group(1), [int(x) for x in m.group(2).split("_")], m.group(3), int(m.group(4))
        decors = decs.split("_") if decs else [None]
        if len(steps) == n:
            combos = [(st, decors[0]) for st in steps]
        elif len(decors) == n:
            combos = [(steps[0], dc) for dc in decors]
        elif len(steps) == 1 and len(decors) == 1:
            combos = [(steps[0], decors[0])] * n
        else:
            combos = [(st, dc) for st in steps for dc in decors]
        return _merge([ctx.part(design, st, dc, title=title, sku=sku) for st, dc in combos]), "set"
    # one item with step, decor and size: CB02-2-NATURAL-30X20, CL01-03-RT2227-23X32, CR02-02-RC921-305X205
    if m := re.fullmatch(r"([A-Z]+\d+)-(\d+)-([A-Z0-9]+)-(\d+X\d+)", s):
        by_cm = ctx.step_from_cm(m.group(1), m.group(4))
        step = int(m.group(2))
        if by_cm is not None and by_cm != step:
            return [ctx.part(m.group(1), by_cm, m.group(3), cm=m.group(4), title=title, sku=sku)], \
                f"step {step} in the SKU, {by_cm} by its size: size used"
        return [ctx.part(m.group(1), step, m.group(3), cm=m.group(4), title=title, sku=sku)], "single"
    # decor and size, no step: CB04-RC476-30X42, CB02-NATURAL-26X38
    if m := re.fullmatch(r"([A-Z]+\d+)-([A-Z0-9]+)-(\d+X\d+)", s):
        step = ctx.step_from_cm(m.group(1), m.group(3))
        if step is None:
            return None, f"size {m.group(3)} cm is not on the {m.group(1)} ladder"
        return [ctx.part(m.group(1), step, m.group(2), cm=m.group(3), title=title, sku=sku)], "single"
    # underscore style: CB02-3_953, CB02-3-2_953 (steps 3 and 2), CB02-3_PHENOLICNATURAL
    if m := re.fullmatch(r"([A-Z]+\d+)[-_](\d+(?:-\d+)*)_([A-Z0-9]+)", s):
        steps = [int(x) for x in m.group(2).split("-")]
        parts = _merge([ctx.part(m.group(1), st, m.group(3), title=title, sku=sku) for st in steps])
        return parts, "single" if len(steps) == 1 else "set"
    # step and decor: ESMB01-01-RC11, CB02-4-PHENOLICNATURAL
    if m := re.fullmatch(r"([A-Z]+\d+)-(\d+)-([A-Z][A-Z0-9]*)", s):
        return [ctx.part(m.group(1), int(m.group(2)), m.group(3), title=title, sku=sku)], "single"
    return None, "SKU shape not recognised"


def _merge(parts: list[Part]) -> list[Part]:
    out: dict[str, Part] = {}
    for p in parts:
        out[p.key] = Part(p.key, out[p.key].quantity + p.quantity, p.hint) if p.key in out else p
    return list(out.values())


def set_key(parts: list[Part]) -> str:
    return "SET-" + "+".join(f"{p.quantity.normalize():f}X{p.key}" if p.quantity != 1 else p.key
                             for p in sorted(parts, key=lambda p: p.key))


# ---- website --------------------------------------------------------------------------------------------------------
def _website_key(row: dict[str, Any], ctx: MatchContext) -> str | None:
    vsku = str(row.get("vsku") or "").strip().upper()
    psku = str(row.get("psku") or "").strip().upper()
    if not re.fullmatch(r"[A-Z]+\d+(-\d+)?", psku):
        return None
    design = psku if _DECORLESS.match(psku) else re.sub(r"-\d+$", "", psku)
    step = None
    if _DECORLESS.match(psku) and "-" in psku:
        design, step = psku.rsplit("-", 1)[0], int(psku.rsplit("-", 1)[1])
    for token in re.split(r"[-_]", vsku):
        if token.isdigit() and len(token) <= 2 and step is None:
            step = int(token)
    if step is None:
        return None
    return ctx.part(design, step, row.get("colour")).key


# ---- the plan -------------------------------------------------------------------------------------------------------
def build_plan(master: list[dict[str, Any]], amazon: list[dict[str, Any]], flipkart: list[dict[str, Any]],
               website: list[dict[str, Any]], website_images: list[dict[str, Any]] | None = None,
               catalogue_pictures: list[dict[str, Any]] | None = None) -> Plan:
    """``master``: design, decor, thickness, size, sku, category. ``amazon``: seller-sku, asin1, item-name, quantity,
    status. ``flipkart``: Seller SKU Id, Flipkart Serial Number, Product Title, System Stock count, Listing Status.
    ``website``: psku, vsku, colour, name."""
    plan = Plan()
    parsed: list[tuple[ProductPlan, bool]] = []
    for row in master:
        p = _master_product(row)
        if p is None:
            if row.get("sku"):
                plan.problems.append(f"master: could not key {row.get('sku')!r} ({row.get('category')})")
            continue
        parsed.append((p, str(row.get("catalogue") or "").strip().lower() == "domestic"))
    # the International ladder is the one the platforms use; Domestic rows are re-keyed onto it by size
    ladder: dict[str, dict[tuple[Decimal, Decimal], int]] = {}
    for p, domestic in parsed:
        if not domestic and p.step is not None and p.width_mm and p.length_mm and not _DECORLESS.match(p.design or ""):
            ladder.setdefault(p.design or "", {})[tuple(sorted((p.width_mm, p.length_mm)))] = p.step  # type: ignore[index]
    for p, domestic in parsed:
        if domestic and p.step is not None and p.width_mm and p.length_mm and p.design in ladder:
            intl = ladder[p.design].get(tuple(sorted((p.width_mm, p.length_mm))))  # type: ignore[arg-type]
            if intl is None:
                plan.problems.append(f"master: Domestic {p.design}-{p.step} ({p.width_mm}×{p.length_mm}) is not "
                                     f"on the International {p.design} ladder; kept as step {p.step}")
            elif intl != p.step:
                p = _rekey(p, intl)
        if p.key in plan.products:
            continue
        plan.products[p.key] = p
    ctx = MatchContext(plan.products)

    feeds: list[tuple[Channel, str, str | None, str, Decimal, bool]] = []
    for r in amazon:
        feeds.append(("amazon", r["seller-sku"], r.get("asin1") or None, r.get("item-name") or "",
                      _num(r.get("quantity")), (r.get("status") or "").strip() == "Active"))
    for r in flipkart:
        feeds.append(("flipkart", r["Seller SKU Id"], r.get("Flipkart Serial Number") or None,
                      r.get("Product Title") or "", _num(r.get("System Stock count")),
                      (r.get("Listing Status") or "").strip().upper() == "ACTIVE"))

    for channel, sku, ext, title, qty, active in feeds:
        sku = sku.strip()
        if not sku:
            continue
        parts, why = parse_sku(sku, ctx, _title(title))
        if parts is None:
            if "parent" not in why:
                plan.problems.append(f"{channel} {sku}: {why}")
            continue
        if why.startswith("step "):
            plan.problems.append(f"{channel} {sku}: {why}")
        for part in parts:
            if part.key not in plan.products:
                plan.products[part.key] = part.hint
        if len(parts) == 1 and parts[0].quantity == 1:
            key = parts[0].key
        else:
            key = set_key(parts)
            if key not in plan.products:
                plan.products[key] = ProductPlan(
                    key=key, name=_title(title) or sku, category=parts[0].hint.category, item_class="set",
                    design=parts[0].hint.design, source="listing", display_sku=sku,
                    parts=[(p.key, p.quantity) for p in parts])
        plan.listings.append(ListingPlan(channel, sku, key, (ext or "").strip() or None, _title(title), qty, active))

    seen: set[str] = set()
    for r in website:
        vsku = str(r.get("vsku") or "").strip()
        if not vsku or vsku in seen:
            continue
        seen.add(vsku)
        key = _website_key(r, ctx)
        if key is None or key not in plan.products:
            plan.problems.append(f"website {vsku}: no catalogue product for it ({r.get('colour') or 'no decor'})")
            continue
        plan.listings.append(ListingPlan("website", vsku, key, None, str(r.get("name") or ""), Decimal(0), True))

    _choose_push(plan)
    plan.opening = opening_stock(plan)
    plan.images = images_for(plan, website_images or [])
    plan.pictures = pictures_for(plan, catalogue_pictures or [])
    return plan


def pictures_for(plan: Plan, pictures: list[dict[str, Any]]) -> dict[str, list[int]]:
    """``pictures``: one entry per picture embedded in the catalogue workbook, with the row it sits on (``design``,
    ``decor``, ``category``, ``sku`` lines, ``catalogue``) and ``slot`` (``picture`` or ``picture2``, the coaster /
    layout column). A picture belongs to every product of its row's design and decor, whatever the size; a row that
    names one item (``CR02-02``, ``TTMBS01-02``) to that item; on placemat rows the first picture goes to the mats and
    the second to the coasters. A set takes the first picture of each part."""
    by_design_decor: dict[tuple[str, str | None], list[str]] = {}
    for p in plan.products.values():
        if p.item_class != "set" and p.design:
            by_design_decor.setdefault((p.design, p.decor), []).append(p.key)
    out: dict[str, list[int]] = {}
    second_on_row = {(str(x.get("sheet")), x.get("row")) for x in pictures if x.get("slot") == "picture2"}

    def give(keys: list[str], index: int) -> None:
        for k in keys:
            if k in plan.products and index not in out.setdefault(k, []):
                out[k].append(index)

    for i, pic in enumerate(pictures):
        design = re.sub(r"\s", "", str(pic.get("design") or "")).upper()
        lines = [ln.strip() for ln in str(pic.get("sku") or "").splitlines() if ln.strip()]
        if design.startswith(("SHAPE", "DECORGALLERY")):
            keys = []
            for line in lines:
                p = _master_product({"category": pic.get("category"), "design": pic.get("design"),
                                     "decor": pic.get("decor"), "size": "", "sku": line})
                if p is not None:
                    keys.append(p.key)
            has_second = (str(pic.get("sheet")), pic.get("row")) in second_on_row
            if pic.get("slot") == "picture2":
                keys = [k for k in keys if k.endswith("-COASTER")]
            elif has_second:
                keys = [k for k in keys if k.endswith("-MAT")]
            give(keys, i)
            continue
        d = None if _DECORLESS.match(re.sub(r"-\d+$", "", design)) else decor(pic.get("decor"))
        if m := re.fullmatch(r"([A-Z]+\d+)[-_]0*(\d+)", design):
            give([key_for(m.group(1), d[0] if d else None, int(m.group(2)))], i)
        elif re.fullmatch(r"[A-Z]+\d+", design):
            give(by_design_decor.get((design, d[0] if d else None), []), i)
    for p in plan.products.values():
        if p.item_class == "set" and p.key not in out:
            firsts = [out[k][0] for k, _q in p.parts if out.get(k)]
            if firsts:
                out[p.key] = list(dict.fromkeys(firsts))[:IMAGES_PER_PRODUCT]
    return out


#: photos kept per product (the website has up to 10 per variant, mostly angles of the same board)
IMAGES_PER_PRODUCT = 4


def images_for(plan: Plan, rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    """``rows``: the website export's *All images* sheet (variant SKU, image type, position, link, on server).

    A product gets the photos of the website variant mapped to it (only those still on the server, in position
    order, up to four); a set gets the first photo of each part. A product of another decor never borrows a photo."""
    by_vsku: dict[str, list[tuple[int, str]]] = {}
    for r in rows:
        if str(r.get("type") or "") != "Variant" or str(r.get("on_server") or "") != "Found":
            continue
        link, vsku = str(r.get("link") or "").strip(), str(r.get("vsku") or "").strip()
        if link and vsku:
            by_vsku.setdefault(vsku, []).append((int(_num(r.get("position"))), link))
    out: dict[str, list[str]] = {}
    for ln in plan.listings:
        if ln.channel == "website" and ln.sku in by_vsku and ln.product_key not in out:
            out[ln.product_key] = [u for _p, u in sorted(by_vsku[ln.sku])][:IMAGES_PER_PRODUCT]
    for p in plan.products.values():
        if p.item_class == "set" and p.key not in out:
            firsts = [out[k][0] for k, _q in p.parts if out.get(k)]
            if firsts:
                out[p.key] = list(dict.fromkeys(firsts))[:IMAGES_PER_PRODUCT]
    return out


def _choose_push(plan: Plan) -> None:
    """One listing per (channel, product) gets the stock: the active one with the highest platform quantity."""
    groups: dict[tuple[str, str], list[ListingPlan]] = {}
    for ln in plan.listings:
        groups.setdefault((ln.channel, ln.product_key), []).append(ln)
    for rows in groups.values():
        best = max(rows, key=lambda ln: (ln.active, ln.platform_qty))
        for ln in rows:
            ln.push_stock = ln is best


def opening_stock(plan: Plan) -> dict[str, Decimal]:
    """The lower of the Amazon and Flipkart quantity per stocked product (per platform, its highest listing).

    A platform that does not list the product does not count; set listings never count (a set holds no stock)."""
    per: dict[str, dict[str, Decimal]] = {}
    for ln in plan.listings:
        p = plan.products[ln.product_key]
        if ln.channel == "website" or p.item_class == "set":
            continue
        cur = per.setdefault(ln.product_key, {})
        cur[ln.channel] = max(cur.get(ln.channel, Decimal(0)), ln.platform_qty)
    return {k: min(v.values()) for k, v in per.items() if min(v.values()) > 0}
