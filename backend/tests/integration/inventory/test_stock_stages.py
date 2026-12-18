"""Stock by stage and boards at a vendor (December scope L3).

Boards (raw-material sheets), work in progress and finished goods per product and location, grouped by where the stock
is; and, for each vendor, the boards sent on a job-work challan, converted against a receipt, returned, and still there,
read from the ledger.

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L3)
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.errors import Conflict, ValidationFailed
from app.modules.challans import conversions
from app.modules.challans import service as challans
from app.modules.challans.schemas import (
    ChallanConversionCreate,
    ChallanConversionLineIn,
    ChallanCreate,
    ChallanLineCreate,
    ChallanType,
    DestinationType,
    LineType,
)
from app.modules.inventory import documents, stages
from app.modules.inventory import service as inventory
from app.modules.inventory.models import Location, Lot
from app.modules.inventory.schemas import RelocationCreate
from app.seed.world import keys
from tests.integration.inventory.world import InvWorld, assert_ledger_consistent

pytestmark = pytest.mark.db
RAVI, MEERA = keys.USERS.RAVI, keys.USERS.MEERA
VENDOR = keys.PARTY_REFS.PRECISION_EDGE


def _walnut_lot(w: InvWorld) -> uuid.UUID:
    with w.system() as uow:
        return uow.session.scalars(
            select(Lot.id).where(Lot.product_id == w.ref("WALNUT_BOARD"), Lot.lot_code == keys.LOTS.WALNUT)
        ).one()


def _rows(w: InvWorld, person: str = RAVI, **filters: object) -> stages.StockByStage:
    return stages.stock_by_stage(w.actor(person), stages.StageFilters.model_validate(filters), limit=200)


def _job_work(w: InvWorld, quantity: str) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Move walnut sheets from bin A-12 to STOCK, then send ``quantity`` of them to Precision Edge on a job-work
    challan and issue it. Returns (challan id, line id, lot id)."""
    lot = _walnut_lot(w)
    with w.system() as uow:
        stock = inventory.default_location(uow, w.warehouse_id).id
    with w.uow(RAVI) as uow:
        documents.relocate(
            uow,
            RelocationCreate(
                product_id=w.ref("WALNUT_BOARD"),
                from_location_id=w.ref(keys.WAREHOUSE_REFS.BIN_A12),
                to_location_id=stock,
                quantity=Decimal(quantity),
                unit="sheets",
                lot_id=lot,
            ),
        )
        challan = challans.create_challan(
            uow,
            ChallanCreate(
                challan_type=ChallanType.JOB_WORK,
                destination_type=DestinationType.FABRICATOR,
                party_id=w.ref(VENDOR),
                lines=[
                    ChallanLineCreate(
                        line_type=LineType.CATALOG,
                        product_id=w.ref("WALNUT_BOARD"),
                        quantity=Decimal(quantity),
                        lot_id=lot,
                    )
                ],
            ),
        )
        challan_id = challan.id
    detail = w.transition_challan(RAVI, challan_id, "issue")
    assert detail.inventory_effect == "posting"
    return challan_id, detail.lines[0].id, lot


def _convert(
    w: InvWorld, challan_id: uuid.UUID, line_id: uuid.UUID, quantity: str, reference: str = "GRN-77"
):  # type: ignore[no-untyped-def]
    with w.uow(RAVI, idempotency_key=str(uuid.uuid7())) as uow:
        version = challans.get_challan(uow, challan_id).version
        detail, _ = conversions.record_conversion_command(
            uow,
            challan_id,
            ChallanConversionCreate(
                expected_version=version,
                reference=reference,
                lines=[ChallanConversionLineIn(line_id=line_id, quantity=Decimal(quantity))],
            ),
        )
        return detail


def _vendor(w: InvWorld, party: str = VENDOR) -> stages.VendorBoards:
    report = stages.vendor_boards(w.actor(RAVI), w.ref(party))
    assert len(report.vendors) == 1
    return report.vendors[0]


def test_stages_split_boards_and_finished_goods(inv_world: InvWorld) -> None:
    w = inv_world
    page = _rows(w)
    by_product = {(r.product_id, r.stage) for r in page.items}
    assert (w.ref("WALNUT_BOARD"), "board") in by_product  # raw-material sheets
    assert (w.ref("OAK_TRAY"), "finished") in by_product
    walnut = next(r for r in page.items if r.product_id == w.ref("WALNUT_BOARD"))
    assert (walnut.location_group, walnut.location_code, Decimal(walnut.quantity)) == (
        "warehouse",
        keys.BINS.A12,
        Decimal(40),
    )
    assert walnut.stock_category is None and walnut.warehouse_code == keys.WAREHOUSES.MAIN
    oak = next(r for r in page.items if r.product_id == w.ref("OAK_TRAY"))
    assert oak.stock_category == "inventory" and oak.uom == "pcs"
    # tabs: per stage the row count and the quantity per unit (sheets and pieces never added together)
    assert page.totals["board"].quantity_by_unit == {"sheets": Decimal(40)}
    assert page.totals["finished"].rows >= 3 and "sheets" not in page.totals["finished"].quantity_by_unit
    assert page.totals["wip"].rows == 0
    boards = _rows(w, stage="board")
    assert {r.stage for r in boards.items} == {"board"} and boards.total == 1
    assert _rows(w, q="walnut").total == 1
    assert _rows(w, location_group="vendor").total == 0


def test_wip_location_stock_is_the_wip_stage(inv_world: InvWorld) -> None:
    w = inv_world
    with w.system() as uow:
        stock = inventory.default_location(uow, w.warehouse_id).id
        wip = inventory.wip_location(uow, w.warehouse_id).id
    # a work order's material issue moves stock into WIP (here posted directly: the same ledger movement)
    with w.uow(RAVI) as uow:
        inventory.post_movement(
            uow,
            inventory.PostingRequest(
                source_type="relocation",
                source_id=uuid.uuid7(),
                purpose="relocate",
                lines=(
                    inventory.PostingLine(
                        product_id=w.ref("ASH_BOARD"),
                        quantity=Decimal(3),
                        uom_code="pcs",
                        from_location_id=stock,
                        to_location_id=wip,
                    ),
                ),
            ),
        )
    wip_rows = _rows(w, stage="wip")
    assert [(r.product_id, Decimal(r.quantity), r.location_code) for r in wip_rows.items] == [
        (w.ref("ASH_BOARD"), Decimal(3), "WIP")
    ]
    assert wip_rows.on_order == []  # no open factory order in this world
    finished = {
        r.location_code for r in _rows(w, stage="finished").items if r.product_id == w.ref("ASH_BOARD")
    }
    assert "WIP" not in finished


def test_boards_at_a_vendor_sent_converted_returned_and_remaining(inv_world: InvWorld) -> None:
    w = inv_world
    challan_id, line_id, lot = _job_work(w, "10")

    # the sheets now sit with the vendor: the "vendors holding stock" group shows them with the party
    held = _rows(w, location_group="vendor")
    assert [(r.party_id, r.stage, Decimal(r.quantity)) for r in held.items] == [
        (w.ref(VENDOR), "board", Decimal(10))
    ]
    assert _rows(w, party_id=w.ref(VENDOR)).total == 1
    vendor = _vendor(w)
    assert vendor.party_name == keys.PARTY_NAMES["PRECISION_EDGE"]
    row = vendor.rows[0]
    assert (row.product_id, row.uom) == (w.ref("WALNUT_BOARD"), "sheets")
    assert (Decimal(row.sent), Decimal(row.converted), Decimal(row.returned), Decimal(row.remaining)) == (
        Decimal(10),
        Decimal(0),
        Decimal(0),
        Decimal(10),
    )

    # the vendor used 4 sheets for the job: recorded against the receipt, they leave the holding as consumed
    detail = _convert(w, challan_id, line_id, "4")
    assert Decimal(detail.lines[0].converted_quantity) == Decimal(4)
    assert Decimal(detail.lines[0].outstanding_quantity) == Decimal(6)
    assert detail.conversions[0].reference == "GRN-77" and detail.conversions[0].posting_id is not None
    assert detail.status == "issued" and detail.capabilities["reverse"].allowed is False
    row = _vendor(w).rows[0]
    assert (Decimal(row.converted), Decimal(row.remaining)) == (Decimal(4), Decimal(6))

    # more than is still out is refused
    with pytest.raises(ValidationFailed) as exc:
        _convert(w, challan_id, line_id, "7")
    assert exc.value.extra["errors"][0]["code"] == "excess_conversion"

    # the other 6 come back on a Return challan: the job-work challan closes itself
    with w.uow(RAVI) as uow:
        ret = challans.create_challan(
            uow,
            ChallanCreate(
                challan_type=ChallanType.RETURN,
                destination_type=DestinationType.FABRICATOR,
                original_challan_id=challan_id,
                lines=[
                    ChallanLineCreate(
                        line_type=LineType.CATALOG,
                        product_id=w.ref("WALNUT_BOARD"),
                        quantity=Decimal(6),
                        original_line_id=line_id,
                        lot_id=lot,
                    )
                ],
            ),
        )
        ret_id = ret.id
    w.transition_challan(RAVI, ret_id, "issue")
    row = _vendor(w).rows[0]
    assert (Decimal(row.sent), Decimal(row.converted), Decimal(row.returned), Decimal(row.remaining)) == (
        Decimal(10),
        Decimal(4),
        Decimal(6),
        Decimal(0),
    )
    assert w.challan(RAVI, challan_id).status == "closed"
    assert _rows(w, location_group="vendor").total == 0
    with pytest.raises(Conflict):
        _convert(w, challan_id, line_id, "1")
    assert_ledger_consistent(w)


def test_vendor_boards_lists_only_vendors_with_boards(inv_world: InvWorld) -> None:
    w = inv_world
    assert stages.vendor_boards(w.actor(RAVI)).vendors == []
    _job_work(w, "2")
    vendors = stages.vendor_boards(w.actor(RAVI)).vendors
    assert [v.party_id for v in vendors] == [w.ref(VENDOR)]
    # a vendor named explicitly is reported even with nothing sent yet
    with w.system() as uow:
        assert (
            uow.session.scalars(select(Location).where(Location.party_id == w.ref("KAVERI"))).first() is None
        )
    assert stages.vendor_boards(w.actor(RAVI), w.ref("KAVERI")).vendors == []


def test_stage_reads_need_stock_read(inv_world: InvWorld) -> None:
    from app.core.errors import Forbidden

    w = inv_world
    actor = w.actor(MEERA)
    if actor.can("inventory.stock.read"):
        assert _rows(w, MEERA).total >= 1
    else:
        with pytest.raises(Forbidden):
            _rows(w, MEERA)


def test_stock_report_downloads_every_row_by_stage(inv_world: InvWorld) -> None:
    """Meeting 2026-12-08: a stock report to generate, as in Infinique. Same filters as the screen; boards first, then
    work in progress, then finished goods; formula-inert CSV named after the business date."""
    import csv
    import io

    w = inv_world
    page = _rows(w)
    name, content = stages.export_csv(w.actor(RAVI), stages.StageFilters())
    assert name.startswith("stock-report-") and name.endswith(".csv")
    text = content.decode("utf-8")
    assert text.startswith("\ufeff")  # BOM, so spreadsheets read it as UTF-8
    lines = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    assert tuple(lines[0]) == stages.REPORT_HEADERS
    body = [line for line in lines[1:] if line[0] != "On order (factory)"]
    assert len(body) == page.total
    order = [line[0] for line in body]
    assert order == sorted(order, key=["Board", "Work in progress", "Finished"].index)
    walnut = next(line for line in body if line[2] and line[1] == next(
        r.product_key for r in page.items if r.product_id == w.ref("WALNUT_BOARD")))
    assert (walnut[0], walnut[5], walnut[6], walnut[7]) == ("Board", "40", "sheets", "Warehouse")

    _name, only_boards = stages.export_csv(w.actor(RAVI), stages.StageFilters(stage="board"))
    rows = [line for line in csv.reader(io.StringIO(only_boards.decode("utf-8").lstrip("\ufeff")))][1:]
    assert {line[0] for line in rows} <= {"Board", "On order (factory)"} and sum(line[0] == "Board" for line in rows) == 1
