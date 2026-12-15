"""The master ↔ Amazon / Flipkart / website matcher: one case per SKU shape the platforms use (2026-12-14 files)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.modules.marketplaces.catalogue_match import MatchContext, build_plan, decor, parse_sku

MASTER = [
    # International ladder (the one the platforms use) and the Domestic sheet's numbering of the same boards
    {"catalogue": "International", "category": "Chopping Boards", "design": "CB02", "decor": "892", "thickness": "6",
     "size": "300×420", "sku": "CB02-4"},
    {"catalogue": "International", "category": "Chopping Boards", "design": "CB02", "decor": "892", "thickness": "6",
     "size": "260×380", "sku": "CB02-3"},
    {"catalogue": "International", "category": "Chopping Boards", "design": "CB02", "decor": "892", "thickness": "6",
     "size": "200×300", "sku": "CB02-2"},
    {"catalogue": "Domestic", "category": "Chopping Boards", "design": "CB02", "decor": "Phenolic Natural",
     "thickness": "6", "size": "300×420", "sku": "CB02-3"},
    {"catalogue": "Domestic", "category": "Clipboards", "design": "CL01", "decor": "892", "thickness": "2.5",
     "size": "160×230", "sku": "CL01-02"},
    {"catalogue": "Domestic", "category": "Clipboards", "design": "CL01", "decor": "892", "thickness": "2.5",
     "size": "230×320", "sku": "CL01-03"},
    {"catalogue": "Domestic", "category": "Clipboards", "design": "CL01", "decor": "892", "thickness": "2.5",
     "size": "240×360", "sku": "CL01-04"},
    {"catalogue": "Domestic", "category": "Menu Boards", "design": "TTMBS01-02", "decor": "Wood / chalk",
     "thickness": "–", "size": "250×271", "sku": "TTMBS01-02"},
    {"catalogue": "Domestic", "category": "Risers & Stands", "design": "CR02-02", "decor": "921", "thickness": "4",
     "size": "281×130×205", "sku": "CR02_02"},
    {"catalogue": "Domestic", "category": "Placemats & Coasters", "design": "Shape 14", "decor": "RT 7033",
     "thickness": "2.5", "size": "Coaster 100×100", "sku": "RT 7033 / Shape 14 – Coaster"},
    {"catalogue": "Domestic", "category": "Placemats & Coasters", "design": "Shape 21", "decor": "Print: Red Rose",
     "thickness": "2.5", "size": "Mat 385×395", "sku": "Shape 21 Red Rose – Mat"},
]


@pytest.fixture
def ctx() -> MatchContext:
    return MatchContext(build_plan(MASTER, [], [], []).products)


def keys(parsed: tuple) -> list[tuple[str, Decimal]]:
    parts, _why = parsed
    assert parts is not None, _why
    return [(p.key, p.quantity) for p in parts]


@pytest.mark.parametrize(("raw", "expected"), [
    ("RC958", ("958", "RC 958")), ("958", ("958", "RC 958")), ("NATURAL", ("PN", "Phenolic Natural")),
    ("PhenolicNatural", ("PN", "Phenolic Natural")), ("PehnolicNatural", ("PN", "Phenolic Natural")),
    ("RC407MG", ("407", "RC 407")), ("RT 7033", ("RT7033", "RT 7033")), ("RCGP", ("GP", "GP")),
])
def test_decor_aliases(raw: str, expected: tuple[str, str]) -> None:
    assert decor(raw) == expected


def test_domestic_rows_take_the_international_step() -> None:
    plan = build_plan(MASTER, [], [], [])
    assert "CB02-PN-4" in plan.products and "CB02-PN-3" not in plan.products
    assert plan.products["CB02-PN-4"].length_mm == Decimal(420)


@pytest.mark.parametrize(("sku", "expected"), [
    ("LAMI-CB02-2-NATURAL-30X20", [("CB02-PN-2", 1)]),            # step, decor and size
    ("LAMI-CB02-NATURAL-42X30", [("CB02-PN-4", 1)]),              # no step: taken from the size
    ("LAMI-CB02-NATURAL-26X38", [("CB02-PN-3", 1)]),              # size in either orientation
    ("LAMI_CB02-3_953", [("CB02-953-3", 1)]),                     # underscore style
    ("LAMI_CB02-4-PhenolicNatural", [("CB02-PN-4", 1)]),
    ("LAMI-ESMB01-01-RC11", [("ESMB01-01", 1)]),                  # menu boards carry no decor
    ("CR02-02-RC921-305X205", [("CR02-921-2", 1)]),
])
def test_single_items(ctx: MatchContext, sku: str, expected: list) -> None:
    assert keys(parse_sku(sku, ctx)) == [(k, Decimal(q)) for k, q in expected]


@pytest.mark.parametrize(("sku", "expected"), [
    ("CB02-4_3_2-953-SO3", {"CB02-953-4": 1, "CB02-953-3": 1, "CB02-953-2": 1}),
    ("CL01-03-671_582-SO2", {"CL01-671-3": 1, "CL01-582-3": 1}),
    ("CB02-4_3-PhenolicNatural-SO2", {"CB02-PN-4": 1, "CB02-PN-3": 1}),
    ("LAMI_CB02-3-2_953", {"CB02-953-3": 1, "CB02-953-2": 1}),
    ("TTMBS01-02-SO2", {"TTMBS01-02": 2}),
    ("TTMBS01-04_08-SO2", {"TTMBS01-04": 1, "TTMBS01-08": 1}),
    ("LAMI_4XBLM_4XBLC", {"SHAPE35-BANANALEAF-MAT": 4, "SHAPE35-BANANALEAF-COASTER": 4}),
    ("LAMI_6XBLCoasters", {"SHAPE35-BANANALEAF-COASTER": 6}),
    ("LAMI-SHN14-RT7033-PMCO-30X45-SO4", {"SHAPE14-RT7033-MAT": 4, "SHAPE14-RT7033-COASTER": 4}),
    ("LAMI-REDROSE-PM-385X395-SO6", {"SHAPE21-REDROSE-MAT": 6}),
    ("A5_RC654X2_CB", {"CL01-654-2": 2}),
])
def test_sets(ctx: MatchContext, sku: str, expected: dict[str, int]) -> None:
    assert dict(keys(parse_sku(sku, ctx))) == {k: Decimal(v) for k, v in expected.items()}


@pytest.mark.parametrize(("sku", "key"), [
    ("LAMI-CB_RC671-A4", "CL01-671-3"), ("FS_CB_RCGP", "CL01-GP-4"), ("CBRC671_A5", "CL01-671-2"),
    ("RC13_A5_CB", "CL01-13-2"), ("LAMI_CB_PehnolicNatural-A5", "CL01-PN-2"),
])
def test_old_clipboard_codes_map_onto_cl01(ctx: MatchContext, sku: str, key: str) -> None:
    assert keys(parse_sku(sku, ctx)) == [(key, Decimal(1))]


def test_tabillo_tables_and_parents(ctx: MatchContext) -> None:
    assert keys(parse_sku("ROUND_600/459_CT-018", ctx)) == [("TABILLO-ROUND-600-459-CT-018", Decimal(1))]
    assert parse_sku("LAMI_CB02_953-parent", ctx) == (None, "variation parent (never sold)")


def test_step_and_size_disagree_uses_the_size(ctx: MatchContext) -> None:
    parts, why = parse_sku("LAMI-CL01-03-RC892-36X24", ctx)
    assert parts is not None and parts[0].key == "CL01-892-4" and "size used" in why


def _amazon(sku: str, qty: str, status: str = "Active") -> dict[str, str]:
    return {"seller-sku": sku, "asin1": "B0TEST", "item-name": f"Item {sku} | more", "quantity": qty, "status": status}


def _flipkart(sku: str, qty: str) -> dict[str, str]:
    return {"Seller SKU Id": f" {sku}", "Flipkart Serial Number": "FSNTEST", "Product Title": sku,
            "System Stock count": qty, "Listing Status": "ACTIVE"}


def test_plan_sets_duplicates_and_opening_stock() -> None:
    plan = build_plan(
        MASTER,
        [_amazon("LAMI-CB02-4-NATURAL-42X30", "20"), _amazon("LAMI-CB02-NATURAL-42X30", "10"),
         _amazon("LAMI_CB02-4_PhenolicNatural", "7", "Inactive"), _amazon("CB02-4_3-PhenolicNatural-SO2", "10"),
         _amazon("LAMI-CB02-3-NATURAL-38X26", "5")],
        [_flipkart("LAMI-CB02-NATURAL-42X30", "12"), _flipkart("CB02-4_3-PhenolicNatural-SO2", "10")],
        [],
    )
    # one set product, made of its parts, shared by both platforms
    sets = [p for p in plan.products.values() if p.item_class == "set"]
    assert len(sets) == 1 and dict(sets[0].parts) == {"CB02-PN-4": Decimal(1), "CB02-PN-3": Decimal(1)}
    # three Amazon SKUs for one board: only the active one with most stock is sent stock
    amazon_42 = [ln for ln in plan.listings if ln.channel == "amazon" and ln.product_key == "CB02-PN-4"]
    assert [ln.sku for ln in amazon_42 if ln.push_stock] == ["LAMI-CB02-4-NATURAL-42X30"]
    # flipkart SKUs are trimmed
    assert {ln.sku for ln in plan.listings if ln.channel == "flipkart"} >= {"LAMI-CB02-NATURAL-42X30"}
    # opening stock: lower of Amazon (highest of its listings, 20) and Flipkart (12); Amazon-only item keeps its own;
    # set listings never count
    assert plan.opening == {"CB02-PN-4": Decimal(12), "CB02-PN-3": Decimal(5)}


def test_website_variants_map_to_catalogue_products() -> None:
    plan = build_plan(MASTER, [], [], [
        {"psku": "CB02", "vsku": "CB02-3-892", "colour": "RC 892", "name": "Chopping Board"},
        {"psku": "SHAPE NO.4", "vsku": "SHAPE NO.4", "colour": "4032 RV", "name": "Oval mats"},
    ])
    assert [(ln.sku, ln.product_key) for ln in plan.listings] == [("CB02-3-892", "CB02-892-3")]
    assert any("SHAPE NO.4" in p for p in plan.problems)


def test_images_come_from_the_website_variant_and_sets_take_one_per_part() -> None:
    site = "https://api.lamikraft.com/uploads"
    plan = build_plan(
        MASTER, [_amazon("CB02-4_3-PhenolicNatural-SO2", "10")], [],
        [{"psku": "CB02", "vsku": "CB02-4-PN", "colour": "Phenolic Natural", "name": "Chopping Board"},
         {"psku": "CB02", "vsku": "CB02-3-PN", "colour": "Phenolic Natural", "name": "Chopping Board"}],
        [{"vsku": "CB02-4-PN", "type": "Variant", "position": 2, "link": f"{site}/b.png", "on_server": "Found"},
         {"vsku": "CB02-4-PN", "type": "Variant", "position": 1, "link": f"{site}/a.png", "on_server": "Found"},
         {"vsku": "CB02-4-PN", "type": "Variant", "position": 3, "link": f"{site}/gone.png", "on_server": "Missing"},
         {"vsku": "CB02-3-PN", "type": "Variant", "position": 1, "link": f"{site}/c.png", "on_server": "Found"},
         {"vsku": None, "type": "Product main", "position": 1, "link": f"{site}/main.png", "on_server": "Found"}],
    )
    assert plan.images["CB02-PN-4"] == [f"{site}/a.png", f"{site}/b.png"]   # position order, missing ones left out
    set_key = next(p.key for p in plan.products.values() if p.item_class == "set")
    assert sorted(plan.images[set_key]) == [f"{site}/a.png", f"{site}/c.png"]  # first photo of each part
    assert "CB02-892-4" not in plan.images                                    # never another decor's photo


def test_catalogue_pictures_go_to_every_size_of_their_design_and_decor() -> None:
    pictures = [
        {"sheet": "International Catalogue", "row": 7, "slot": "picture", "design": "CB02", "decor": "892",
         "category": "Chopping Boards", "sku": "CB02-4\nCB02-3\nCB02-2", "catalogue": "International"},
        {"sheet": "Domestic Catalogue", "row": 9, "slot": "picture", "design": "TTMBS01-02", "decor": "Wood / chalk",
         "category": "Menu Boards", "sku": "TTMBS01-02", "catalogue": "Domestic"},
        {"sheet": "Domestic Catalogue", "row": 12, "slot": "picture", "design": "Shape 14", "decor": "RT 7033",
         "category": "Placemats & Coasters", "sku": "RT 7033 / Shape 14 – Coaster", "catalogue": "Domestic"},
        {"sheet": "Domestic Catalogue", "row": 20, "slot": "picture", "design": "Shape 21", "decor": "Print: Red Rose",
         "category": "Placemats & Coasters", "sku": "Shape 21 Red Rose – Mat", "catalogue": "Domestic"},
    ]
    plan = build_plan(MASTER, [_amazon("TTMBS01-02-SO2", "5")], [], [], [], pictures)
    assert plan.pictures["CB02-892-4"] == [0] and plan.pictures["CB02-892-2"] == [0]
    assert "CB02-PN-4" not in plan.pictures                        # never another decor's picture
    assert plan.pictures["TTMBS01-02"] == [1]                      # a row that names one item
    assert plan.pictures["SHAPE14-RT7033-COASTER"] == [2]
    assert plan.pictures["SHAPE21-REDROSE-MAT"] == [3]
    assert plan.pictures["SET-2XTTMBS01-02"] == [1]                # a set: the first picture of each part
