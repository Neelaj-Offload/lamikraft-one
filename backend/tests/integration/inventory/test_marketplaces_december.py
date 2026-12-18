"""December scope L2: channel low-stock rules, ONLINE stock and settlement reports.

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L2)
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from app.core.errors import Conflict, Forbidden, ValidationFailed
from app.modules.inventory import categories, documents
from app.modules.inventory import service as inventory
from app.modules.inventory.models import Location, StockBalance
from app.modules.inventory.schemas import RelocationCreate
from app.modules.marketplaces import service as mk
from app.modules.marketplaces import settlements as st
from app.platform.uow import UnitOfWork
from app.seed.world import keys
from tests.integration.catalogue.world import upload_file
from tests.integration.inventory.world import InvWorld, assert_ledger_consistent

pytestmark = pytest.mark.db
SAHIL, RAVI, MEERA, ANANYA = keys.USERS.SAHIL, keys.USERS.RAVI, keys.USERS.MEERA, keys.USERS.ANANYA
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "settlements"


def _channel(w: InvWorld, code: str) -> mk.ChannelRead:
    with UnitOfWork(w.actor(SAHIL)) as uow:
        return next(c for c in mk.list_channels(uow) if c.code == code)


def _map(w: InvWorld, channel_id: object, sku: str, product: str) -> None:
    with UnitOfWork(w.actor(SAHIL)) as uow:
        mk.create_listing(uow, channel_id, mk.ListingCreate(product_id=w.ref(product), channel_sku=sku))  # type: ignore[arg-type]


def _location(w: InvWorld, code: str) -> Location:
    with w.system() as uow:
        loc = uow.session.scalars(select(Location).where(Location.warehouse_id == w.warehouse_id, Location.code == code)).one()
        uow.session.expunge(loc)
        return loc


def _on_hand(w: InvWorld, product: str, code: str) -> Decimal:
    loc = _location(w, code)
    with w.system() as uow:
        value = uow.session.scalar(select(func.coalesce(func.sum(StockBalance.quantity), 0)).where(
            StockBalance.location_id == loc.id, StockBalance.product_id == w.ref(product)))
    return Decimal(value)


def _to_online(w: InvWorld, product: str, qty: int) -> None:
    with w.system() as uow:
        stock = inventory.default_location(uow, w.warehouse_id).id
    online = _location(w, "ONLINE").id
    with w.uow(RAVI) as uow:
        documents.relocate(uow, RelocationCreate(product_id=w.ref(product), from_location_id=stock, to_location_id=online,
                                                 quantity=Decimal(qty), unit="pcs"))


def _listing(w: InvWorld, channel_id: object, sku: str) -> mk.ListingRead:
    return next(ln for ln in mk.get_channel(w.actor(SAHIL), channel_id).listings if ln.channel_sku == sku)  # type: ignore[arg-type]


# ---- online stock ---------------------------------------------------------------------------------------------------
def test_online_location_is_provisioned_and_not_available_to_sell(inv_world: InvWorld) -> None:
    w = inv_world
    online = _location(w, "ONLINE")
    assert (online.stock_category, online.location_type, online.counts_available, online.is_stock_bearing) == (
        "online", "internal", False, True)
    available_before = w.summary("OAK_TRAY")[0]
    _to_online(w, "OAK_TRAY", 4)
    assert w.summary("OAK_TRAY")[0] == available_before - 4  # regular sales and reservations no longer see it
    row = next(r for r in categories.stock_by_category(w.actor(RAVI), categories.CategoryFilters(), limit=200).items
               if r.product_id == w.ref("OAK_TRAY"))
    assert Decimal(row.online) == 4 and Decimal(row.total) == Decimal(row.inventory) + 4
    only_online = categories.stock_by_category(w.actor(RAVI), categories.CategoryFilters(category="online"), limit=200)
    assert {r.product_id for r in only_online.items} == {w.ref("OAK_TRAY")}
    assert Decimal(categories.category_totals(w.actor(RAVI), categories.CategoryFilters())["online"]) == 4


def test_push_counts_online_and_orders_take_online_first(inv_world: InvWorld) -> None:
    w = inv_world
    ch = _channel(w, "amazon_in")
    _map(w, ch.id, "LK-OAK-450", "OAK_TRAY")
    total_free = w.summary("OAK_TRAY")[0]
    _to_online(w, "OAK_TRAY", 4)
    listing = _listing(w, ch.id, "LK-OAK-450")
    assert (Decimal(listing.free_quantity), Decimal(listing.online_quantity)) == (total_free, Decimal(4))
    with UnitOfWork(w.actor(RAVI)) as uow:
        mk.sync_channel(uow, ch.id)
    listing = _listing(w, ch.id, "LK-OAK-450")
    assert Decimal(listing.last_pushed_qty or "0") == total_free and listing.stock_state == "ok"

    available = w.summary("OAK_TRAY")[0]
    with UnitOfWork(w.actor(RAVI)) as uow:
        order = mk._order_read(mk.simulate_order(uow, ch.id, mk.SimulatedOrder(channel_sku="LK-OAK-450", quantity=6)))
    assert order.status == "posted" and order.lines[0]["from_online"] == "4"
    assert _on_hand(w, "OAK_TRAY", "ONLINE") == 0  # the 4 online cartons went first
    assert w.summary("OAK_TRAY")[0] == available - 2  # then 2 from the inventory
    with w.system() as uow:
        moves = uow.session.execute(text(
            "SELECT count(*) FROM inventory_stock_movement m JOIN inventory_stock_posting p ON p.id = m.posting_id "
            "WHERE p.id = :pid"), {"pid": order.posting_id}).scalar()
    assert moves == 2
    assert_ledger_consistent(w)


def test_order_beyond_online_plus_inventory_is_held(inv_world: InvWorld) -> None:
    w = inv_world
    ch = _channel(w, "flipkart")
    _map(w, ch.id, "FK-MT", "MAPLE_TRIVET")
    _to_online(w, "MAPLE_TRIVET", 10)
    free = Decimal(_listing(w, ch.id, "FK-MT").free_quantity)
    with UnitOfWork(w.actor(RAVI)) as uow:
        held = mk._order_read(mk.simulate_order(uow, ch.id, mk.SimulatedOrder(channel_sku="FK-MT", quantity=int(free) + 1)))
    assert held.status == "needs_attention" and "free stock" in (held.attention_reason or "")
    assert _on_hand(w, "MAPLE_TRIVET", "ONLINE") == 10


# ---- low-stock rules ------------------------------------------------------------------------------------------------
def test_low_stock_rules_flag_and_pause_the_push(inv_world: InvWorld) -> None:
    w = inv_world
    ch = _channel(w, "pepperfry")
    assert (Decimal(ch.flag_below), Decimal(ch.pause_below), ch.low_stock_count) == (Decimal(10), Decimal(5), 0)
    _map(w, ch.id, "PF-MT", "MAPLE_TRIVET")
    free = Decimal(_listing(w, ch.id, "PF-MT").free_quantity)

    def rules(flag: Decimal, pause: Decimal, person: str = SAHIL) -> None:
        with UnitOfWork(w.actor(person)) as uow:
            version = mk.get_channel(uow, ch.id).version
            mk.update_channel(uow, ch.id, mk.ChannelUpdate(expected_version=version, flag_below=flag, pause_below=pause))

    def push() -> mk.ListingRead:
        with UnitOfWork(w.actor(RAVI)) as uow:
            mk.sync_channel(uow, ch.id)
        return _listing(w, ch.id, "PF-MT")

    rules(free + 1, Decimal(0))
    pushed = push()
    assert pushed.stock_state == "low_stock" and Decimal(pushed.last_pushed_qty or "") == free
    assert mk.get_channel(w.actor(SAHIL), ch.id).low_stock_count == 1
    rules(free + 1, free + 1)
    pushed = push()
    assert pushed.stock_state == "paused_low_stock" and Decimal(pushed.last_pushed_qty or "-1") == 0
    rules(Decimal(10), Decimal(5))
    pushed = push()
    assert pushed.stock_state == "ok" and Decimal(pushed.last_pushed_qty or "") == free
    assert mk.get_channel(w.actor(SAHIL), ch.id).low_stock_count == 0

    with pytest.raises(ValidationFailed):
        rules(Decimal(3), Decimal(4))  # pause above flag
    with pytest.raises(ValidationFailed):
        rules(Decimal(3), Decimal(-1))
    with pytest.raises(Forbidden):
        rules(Decimal(20), Decimal(10), person=MEERA)


def test_low_stock_asks_operations_to_plan_the_next_run_and_clears_itself(inv_world: InvWorld) -> None:
    """Meeting 2026-12-08: below the flag level the product needs its next production run. One inbox item per product,
    offered to the members who run the channels (management, operations), closing itself once stock is back to ok."""
    from app.modules.tasks.models import Task, TaskCandidate
    from tests.support import drain

    w = inv_world
    ch = _channel(w, "pepperfry")
    _map(w, ch.id, "PF-MT", "MAPLE_TRIVET")
    free = Decimal(_listing(w, ch.id, "PF-MT").free_quantity)

    def rules_and_sync(flag: Decimal, pause: Decimal) -> None:
        with UnitOfWork(w.actor(SAHIL)) as uow:
            version = mk.get_channel(uow, ch.id).version
            mk.update_channel(uow, ch.id, mk.ChannelUpdate(expected_version=version, flag_below=flag, pause_below=pause))
        with UnitOfWork(w.actor(RAVI)) as uow:
            mk.sync_channel(uow, ch.id)
        drain()

    def plan_tasks(*states: str) -> list[Task]:
        with w.system() as uow:
            rows = list(uow.session.scalars(select(Task).where(
                Task.kind == "marketplace_low_stock", Task.primary_ref_id == w.ref("MAPLE_TRIVET"),
                Task.state.in_(states))))
            for row in rows:
                uow.session.expunge(row)
        return rows

    rules_and_sync(Decimal(10), Decimal(5))
    assert plan_tasks("open", "in_progress") == []  # enough stock: nothing to plan

    rules_and_sync(free + 1, Decimal(0))  # below the flag level
    [task] = plan_tasks("open", "in_progress")
    assert task.title.startswith("Plan more ") and task.title.endswith("low on Pepperfry")
    assert task.facts["listings"] == [{"channel": "Pepperfry", "sku": "PF-MT", "state": "low_stock",
                                       "quantity": format(free.normalize(), "f")}]
    with w.system() as uow:
        candidates = set(uow.session.scalars(select(TaskCandidate.user_id).where(TaskCandidate.task_id == task.id)))
    assert {w.user_id(SAHIL), w.user_id(RAVI)} <= candidates and w.user_id(MEERA) not in candidates

    rules_and_sync(free + 1, free + 1)  # paused: still the same single item
    [again] = plan_tasks("open", "in_progress")
    assert again.id == task.id and again.facts["paused"] == 1

    rules_and_sync(Decimal(10), Decimal(5))  # back to ok: the item closes by itself
    assert plan_tasks("open", "in_progress") == []
    [closed] = plan_tasks("done")
    assert closed.id == task.id


# ---- settlement reports ---------------------------------------------------------------------------------------------
def _upload(w: InvWorld, person: str, name: str, data: bytes | None = None) -> object:
    return upload_file(w.actor(person), data if data is not None else (FIXTURES / name).read_bytes(), name, purpose="import")


def _import(w: InvWorld, person: str, channel_id: object, file_id: object, **extra: object) -> st.SettlementDetail:
    with UnitOfWork(w.actor(person)) as uow:
        sid = st.import_settlement(uow, channel_id, st.SettlementImport.model_validate({"file_id": str(file_id), **extra})).id  # type: ignore[arg-type]
    return st.get_settlement(w.actor(person), sid)


def test_amazon_settlement_import_and_report_by_product(inv_world: InvWorld) -> None:
    w = inv_world
    ch = _channel(w, "amazon_in")
    _map(w, ch.id, "LK-OAK-450", "OAK_TRAY")
    _map(w, ch.id, "LK-MT-300", "MAPLE_TRIVET")
    file_id = _upload(w, ANANYA, "amazon_flat_file_v2.txt")
    detail = _import(w, ANANYA, ch.id, file_id)
    assert (detail.parser, detail.external_ref, detail.currency) == ("amazon", "12345678901", "INR")
    assert (str(detail.period_from), str(detail.period_to)) == ("2026-10-01", "2026-10-14")
    assert (detail.gross, detail.deductions, detail.other, detail.net) == ("1480.00", "-445.00", "50.00", "1085.00")
    assert detail.line_count == 13 and detail.unmapped_count == 1
    assert [(u.channel_sku, u.lines, u.amount) for u in detail.unmapped_skus] == [("UNMAPPED-1", 2, "255.00")]
    assert {h.heading for h in detail.headings} >= {"Commission", "FBA Pick & Pack Fee", "TCS-IGST", "Cost of Advertising"}
    assert detail.uploaded_by_name

    report = st.report_by_product(w.actor(MEERA), detail.id)  # sales reads settlements
    # largest first: Cost of Advertising -200, Commission -195 (-150 -75 -45 +75 refunded), pick & pack -40, TCS -10
    assert report.deduction_headings == ["Cost of Advertising", "Commission", "FBA Pick & Pack Fee", "TCS-IGST"]
    oak = next(r for r in report.rows if r.product_id == w.ref("OAK_TRAY"))
    assert (oak.units, oak.gross, oak.net) == ("1", "680.00", "555.00")
    assert (oak.deductions["Commission"], oak.deductions["FBA Pick & Pack Fee"], oak.deductions["TCS-IGST"]) == (
        "-75.00", "-40.00", "-10.00")
    assert oak.deductions["Cost of Advertising"] == "0.00"
    trivet = next(r for r in report.rows if r.product_id == w.ref("MAPLE_TRIVET"))
    assert (trivet.units, trivet.gross, trivet.net, trivet.product_key) == ("1", "500.00", "425.00", trivet.product_key)
    unmapped = next(r for r in report.rows if r.channel_sku == "UNMAPPED-1")
    assert (unmapped.mapped, unmapped.units, unmapped.net) == (False, "1", "255.00")
    account = report.rows[-1]
    assert (account.product_id, account.channel_sku, account.other, account.net) == (None, None, "50.00", "-150.00")
    assert (report.totals.units, report.totals.gross, report.totals.other, report.totals.net) == ("3", "1480.00", "50.00", "1085.00")
    assert sum(Decimal(v) for v in report.totals.deductions.values()) == Decimal("-445.00")

    listed = st.list_settlements(w.actor(SAHIL), ch.id)
    assert [s.id for s in listed] == [detail.id]
    with w.system() as uow:
        events = uow.session.execute(text("SELECT count(*) FROM domain_event WHERE event_type = 'marketplaces.settlement.imported' "
                                          "AND aggregate_id = :id"), {"id": detail.id}).scalar()
    assert events == 1
    with pytest.raises(Conflict):  # the same file imports once per channel
        _import(w, ANANYA, ch.id, file_id)


def test_generic_template_for_pepperfry_and_permissions(inv_world: InvWorld) -> None:
    w = inv_world
    ch = _channel(w, "pepperfry")
    _map(w, ch.id, "PF-OAK", "OAK_TRAY")
    assert st.template_csv().decode("utf-8-sig").startswith('"order_id","sku","heading","amount"')
    file_id = _upload(w, SAHIL, "generic_template.csv")
    detail = _import(w, SAHIL, ch.id, file_id)
    assert (detail.parser, detail.gross, detail.deductions, detail.other, detail.net) == (
        "generic", "1200.00", "-260.00", "30.00", "970.00")
    assert detail.unmapped_count == 0
    report = st.report_by_product(w.actor(ANANYA), detail.id)
    oak = next(r for r in report.rows if r.product_id == w.ref("OAK_TRAY"))
    assert (oak.units, oak.gross, oak.deductions["Commission"], oak.deductions["Shipping"], oak.net) == (
        "2", "1200.00", "-180.00", "-60.00", "960.00")

    amazon = _channel(w, "amazon_in")
    wrong = _upload(w, SAHIL, "generic_template.csv")
    with pytest.raises(ValidationFailed) as excinfo:  # Amazon reads its flat file, not the template
        _import(w, SAHIL, amazon.id, wrong)
    assert excinfo.value.extra["errors"][0]["code"] == "wrong_layout"
    bad = _upload(w, SAHIL, "bad.csv", b"order_id,sku,heading,amount\n1,A,Sale,12x\n")
    with pytest.raises(ValidationFailed):
        _import(w, SAHIL, ch.id, bad)

    meera_file = _upload(w, MEERA, "generic_template.csv")
    with pytest.raises(Forbidden):  # sales reads settlements but does not import them
        _import(w, MEERA, amazon.id, meera_file)
    with pytest.raises(Forbidden):  # operations does not see settlements
        st.list_settlements(w.actor(RAVI), ch.id)
