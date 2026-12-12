"""December 2026 scope, L4 (docs/superpowers/specs/2026-12-12-december-scope-design.md): billing entities on purchase
orders (the ``billing_entities`` setting, CROWN default and PANELART in the demo world), line description and photo
(with the product's primary image standing in), the order date pinned to the server's business date, vendor payments
with allocations to handed-off bills and advances, and payables by step."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.errors import AppError, Conflict, Forbidden, ValidationFailed
from app.modules.catalogue import media
from app.modules.catalogue.media import MediaAttach
from app.modules.procurement import matching, payments, purchase_orders
from app.modules.procurement.models import PurchaseOrder
from app.modules.procurement.schemas import (
    PaymentAllocationIn,
    PoCreate,
    PoLineDetails,
    PoLineIn,
    PoTransition,
    PoUpdate,
    VendorPaymentCreate,
)
from app.platform.events.models import DomainEvent
from app.platform.files import service as files
from app.platform.org import service as settings_service
from app.platform.uow import UnitOfWork
from app.seed.world import keys
from tests.integration.catalogue.world import media_storage, upload_file  # noqa: F401
from tests.integration.procurement.world import ANANYA, MEERA, PRIYA, SAHIL, TARA, PqlWorld
from tests.unit.files.test_sniff import PDF, image_bytes

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("media_storage")]

CROWN, PANELART = keys.BILLING_ENTITIES.CROWN, keys.BILLING_ENTITIES.PANELART
PNG = image_bytes("PNG", (12, 8))


def _codes(exc: pytest.ExceptionInfo[ValidationFailed]) -> list[str]:
    return [e["code"] for e in exc.value.extra["errors"]]


def _events(w: PqlWorld, name: str) -> list[DomainEvent]:
    with w.system() as uow:
        return list(uow.session.scalars(select(DomainEvent).where(DomainEvent.company_id == w.company_id,
                                                                  DomainEvent.event_type == name)))


def _create(w: PqlWorld, *, person: str = TARA, entity: str | None = None, **line: Any) -> uuid.UUID:
    with w.uow(person) as uow:
        po = purchase_orders.create_purchase_order(uow, PoCreate(
            vendor_party_id=w.ref("KAVERI"), warehouse_id=w.warehouse_id, billing_entity_code=entity,
            lines=[PoLineIn(product_id=w.ref(line.pop("product", "OAK_TRAY")), quantity=Decimal(line.pop("qty", "48")),
                            unit_price=Decimal(line.pop("price", "310.5")),
                            expected_date=w.ctx.clock.now().date() + timedelta(days=5), **line)]))
        return po.id


def _issue(w: PqlWorld, po_id: uuid.UUID) -> None:
    w.po_action(po_id, "submit")
    w.po_action(po_id, "approve", SAHIL)
    w.po_action(po_id, "issue")


def _handed_off_bill(w: PqlWorld, number: str, *, entity: str | None = None) -> tuple[uuid.UUID, uuid.UUID]:
    """An issued PO for 48 oak trays at INR 310.5 (accepted on receipt, no QC), billed and handed to finance."""
    po_id = _create(w, entity=entity)
    _issue(w, po_id)
    w.receive(po_id, (1, "48", None))
    bill = w.bill(po_id, number, (1, "48", "310.5"))
    assert bill.match_status == "matched" and str(bill.total_amount) == "14904.0000"
    with w.uow(ANANYA) as uow:
        matching.hand_off(uow, bill.id, bill.version)
    return po_id, bill.id


def _pay(w: PqlWorld, person: str, *allocs: tuple[str, uuid.UUID, str], amount: str | None = None,
         **extra: Any) -> Any:
    allocations = [PaymentAllocationIn(**{("vendor_bill_id" if kind == "bill" else "purchase_order_id"): target,
                                   "amount": Decimal(value)}) for kind, target, value in allocs]
    total = amount or str(sum((Decimal(v) for _k, _t, v in allocs), Decimal(0)))
    with w.uow(person, idempotency_key=str(uuid.uuid7())) as uow:
        payment = payments.record_payment(uow, VendorPaymentCreate(
            vendor_party_id=w.ref("KAVERI"), amount=Decimal(total), mode=extra.pop("mode", "bank_transfer"),
            allocations=allocations, **extra))
        return payments.read_payment(uow, payment)


# ---- billing entities -------------------------------------------------------------------------------------------
def test_seeded_entities_default_and_the_fixture_po(pql_world: PqlWorld) -> None:
    w = pql_world
    with w.uow(PRIYA) as uow:
        value = settings_service.get_setting(uow, "billing_entities").value
        fixture = purchase_orders.get_by_number(uow, keys.PURCHASE_ORDERS.KAVERI_WALNUT)
    assert [(e["code"], e["name"], e["is_default"], e["market"]) for e in value["entities"]] == [
        (CROWN, "Crown", True, "export"), (PANELART, "Panel Art", False, "domestic")]
    assert fixture.billing_entity is not None and fixture.billing_entity.code == CROWN
    detail = fixture.billing_entity_detail
    assert detail is not None and detail.configured
    assert (detail.legal_name, detail.gstin, detail.address_lines) == (
        keys.BILLING_ENTITY_DETAILS[CROWN]["legal_name"], keys.BILLING_ENTITY_DETAILS[CROWN]["gstin"],
        keys.BILLING_ENTITY_DETAILS[CROWN]["address_lines"])


def test_entity_on_create_update_and_rejected_codes(pql_world: PqlWorld) -> None:
    w = pql_world
    default_po = _create(w)
    panel_po = _create(w, entity=PANELART)
    assert w.po(default_po).billing_entity_code == CROWN and w.po(panel_po).billing_entity_code == PANELART
    with w.uow(TARA) as uow, pytest.raises(ValidationFailed) as unknown:
        purchase_orders.create_purchase_order(uow, PoCreate(
            vendor_party_id=w.ref("KAVERI"), warehouse_id=w.warehouse_id, billing_entity_code="NOPE",
            lines=[PoLineIn(product_id=w.ref("OAK_TRAY"), quantity=Decimal(1), unit_price=Decimal(1),
                            expected_date=w.ctx.clock.now().date())]))
    assert _codes(unknown) == ["unknown_billing_entity"]
    # a draft moves to the other entity; a submitted order no longer changes
    version = w.po(default_po).version  # read before the persona's unit of work (one connection in tests)
    with w.uow(TARA) as uow:
        po = purchase_orders.update_purchase_order(uow, default_po, PoUpdate(
            expected_version=version, billing_entity_code=PANELART))
        assert po.billing_entity_code == PANELART
    w.po_action(panel_po, "submit")
    version = w.po(panel_po).version
    with w.uow(TARA) as uow, pytest.raises(AppError):
        purchase_orders.update_purchase_order(uow, panel_po, PoUpdate(
            expected_version=version, billing_entity_code=CROWN))


def test_list_tabs_filter_and_totals_per_entity(pql_world: PqlWorld) -> None:
    w = pql_world
    crown = _create(w, qty="10", price="100")  # INR 1,000.0000
    _create(w, entity=PANELART, qty="4", price="250")  # INR 1,000.0000
    _create(w, entity=PANELART, qty="2", price="50")  # INR 100.0000
    cancelled = _create(w, entity=PANELART, qty="1", price="999")
    w.po_action(cancelled, "cancel", reason="Ordered twice")
    with w.uow(TARA) as uow:
        panel = purchase_orders.list_purchase_orders(uow, billing_entity_code=PANELART)
        crown_page = purchase_orders.list_purchase_orders(uow, billing_entity_code=CROWN)
        totals = purchase_orders.entity_totals(uow)
    assert panel.total == 3 and {i.billing_entity.code for i in panel.items} == {PANELART}  # type: ignore[union-attr]
    assert crown in {i.id for i in crown_page.items} and crown_page.total == 2  # with the fixture PO
    by_code = {t.billing_entity.code: t for t in totals.entities}  # type: ignore[union-attr]
    assert list(by_code) == [CROWN, PANELART]
    assert by_code[PANELART].count == 2 and [(t.currency, str(t.amount)) for t in by_code[PANELART].totals] == [
        ("INR", "1100.0000")]
    # the fixture PO: 60 sheets x INR 4,850 = 291,000 plus this test's INR 1,000
    assert [(t.currency, str(t.amount)) for t in by_code[CROWN].totals] == [("INR", "292000.0000")]
    assert totals.all.billing_entity is None and totals.all.count == 4
    assert [(t.currency, str(t.amount)) for t in totals.all.totals] == [("INR", "293100.0000")]
    with w.uow(TARA) as uow:
        with_cancelled = purchase_orders.entity_totals(uow, status=["cancelled"])
    assert with_cancelled.all.count == 1


def test_company_without_entities_accepts_no_code(pql_world: PqlWorld) -> None:
    w = pql_world
    with w.uow(PRIYA, step_up=True) as uow:
        current = settings_service.get_setting(uow, "billing_entities")
        settings_service.update_setting(uow, "billing_entities", value={"entities": []},
                                        expected_version=current.version)
    assert w.po(_create(w)).billing_entity_code is None
    with pytest.raises(ValidationFailed) as refused:
        _create(w, entity=CROWN)
    assert _codes(refused) == ["unknown_billing_entity"]
    with w.uow(TARA) as uow:  # older orders keep their code and show it unconfigured
        fixture = purchase_orders.get_by_number(uow, keys.PURCHASE_ORDERS.KAVERI_WALNUT)
    assert fixture.billing_entity_detail is not None and not fixture.billing_entity_detail.configured


def test_entities_setting_needs_exactly_one_default(pql_world: PqlWorld) -> None:
    w = pql_world
    entity = {"code": "X1", "name": "X", "legal_name": "X Ltd", "is_default": False}
    with w.uow(PRIYA, step_up=True) as uow:
        current = settings_service.get_setting(uow, "billing_entities")
        with pytest.raises(AppError):
            settings_service.update_setting(uow, "billing_entities", value={"entities": [entity]},
                                            expected_version=current.version)
        with pytest.raises(AppError):
            settings_service.update_setting(
                uow, "billing_entities", value={"entities": [{**entity, "is_default": True}, {**entity, "name": "Y"}]},
                expected_version=current.version)


# ---- line description and photo -----------------------------------------------------------------------------------
def test_line_description_photo_and_product_stand_in(pql_world: PqlWorld) -> None:
    w = pql_world
    photo = upload_file(w.actor(TARA), PNG, "tray-sketch.png")
    po_id = _create(w, description="Edge banded both sides.\nLogo engraved bottom left.", photo_file_id=photo)
    with w.uow(TARA) as uow:
        [line] = purchase_orders.get_purchase_order(uow, po_id).lines
    assert line.description == "Edge banded both sides.\nLogo engraved bottom left."
    assert line.photo is not None and (line.photo.file_id, line.photo.source) == (photo, "line")
    assert line.photo.url == f"/api/v1/files/{photo}/content"
    # without a line photo the product's primary image stands in
    product_photo = upload_file(w.actor(PRIYA), image_bytes("PNG", (9, 9)), "oak-tray.png")
    with UnitOfWork(w.actor(PRIYA)) as uow:
        media.attach_media(uow, w.ref("OAK_TRAY"), MediaAttach(file_id=product_photo, media_type="image"))  # type: ignore[arg-type]
    with w.uow(TARA) as uow:
        version = purchase_orders.get_purchase_order(uow, po_id).lines[0].version
        detail = purchase_orders.detail(uow, purchase_orders.update_line_details(
            uow, po_id, line.id, PoLineDetails(expected_version=version, photo_file_id=None)))
    [line] = detail.lines
    assert line.description is not None  # left out of the request: kept
    assert line.photo is not None and (line.photo.file_id, line.photo.source) == (product_photo, "product")
    # the line photo is readable by whoever can read the order (Sahil did not upload it)
    with w.uow(TARA) as uow:
        purchase_orders.update_line_details(uow, po_id, line.id, PoLineDetails(
            expected_version=line.version, description=None, photo_file_id=photo))
    with w.uow(SAHIL) as uow:
        assert files.get_readable(uow, photo).id == photo
        [line] = purchase_orders.get_purchase_order(uow, po_id).lines
    assert line.description is None and line.photo is not None and line.photo.source == "line"


def test_line_photo_must_be_an_image_and_lines_change_only_in_draft(pql_world: PqlWorld) -> None:
    w = pql_world
    pdf = upload_file(w.actor(TARA), PDF, "spec.pdf", purpose="document")
    with pytest.raises(ValidationFailed) as not_image:
        _create(w, photo_file_id=pdf)
    assert _codes(not_image) == ["not_an_image"]
    with pytest.raises(ValidationError):
        PoLineIn(product_id=uuid.uuid7(), quantity=Decimal(1), description="x" * 4001)
    po_id = _create(w, description="First words")
    _issue(w, po_id)
    [line] = w.po_lines(po_id)
    with w.uow(TARA) as uow, pytest.raises(AppError):
        purchase_orders.update_line_details(uow, po_id, line.id, PoLineDetails(
            expected_version=line.version, description="Changed after issue"))
    assert w.po_lines(po_id)[0].description == "First words"


# ---- the order date ---------------------------------------------------------------------------------------------------
def test_order_date_is_the_business_date_and_never_taken_or_changed(pql_world: PqlWorld) -> None:
    w = pql_world
    body = {"vendor_party_id": str(w.ref("KAVERI")), "warehouse_id": str(w.warehouse_id),
            "lines": [{"product_id": str(w.ref("OAK_TRAY")), "quantity": "1", "unit_price": "1"}]}
    with pytest.raises(ValidationError) as on_create:
        PoCreate.model_validate({**body, "order_date": "2026-01-01"})
    assert on_create.value.errors()[0]["type"] == "extra_forbidden"
    with pytest.raises(ValidationError):
        PoUpdate.model_validate({"expected_version": 1, "order_date": "2026-01-01"})
    assert "order_date" not in PoCreate.model_fields and "order_date" not in PoUpdate.model_fields
    # created late in the evening IST: the order date is the company's local date, not the UTC one
    w.at(w.ctx.clock.now().replace(hour=19, minute=0))  # 19:00 UTC = 00:30 IST next day
    po_id = _create(w)
    created_on = w.po(po_id).order_date
    assert created_on == (w.ctx.clock.now() + timedelta(hours=5, minutes=30)).date()
    # editing, submitting and approving days later never moves it
    w.at(w.ctx.clock.now() + timedelta(days=3))
    version = w.po(po_id).version
    with w.uow(TARA) as uow:
        purchase_orders.update_purchase_order(uow, po_id, PoUpdate(expected_version=version, notes="Rush"))
    _issue(w, po_id)
    assert w.po(po_id).order_date == created_on


# ---- vendor payments ---------------------------------------------------------------------------------------------------
def test_part_then_full_payment_of_a_handed_off_bill(pql_world: PqlWorld) -> None:
    w = pql_world
    po_id, bill_id = _handed_off_bill(w, "KTS/2201")
    first = _pay(w, SAHIL, ("bill", bill_id, "10000"), reference="UTR 4411", payment_date=w.ctx.clock.now().date())
    assert first.payment_number == "VP-2026-0001" and first.currency == "INR" and str(first.amount) == "10000.0000"
    assert first.billing_entity is not None and first.billing_entity.code == CROWN  # from the order
    assert first.allocations[0].vendor_bill is not None and first.allocations[0].vendor_bill.number == "KTS/2201"
    with w.uow(ANANYA) as uow:
        bill = matching.get_bill(uow, bill_id)
    assert (bill.payment_status, str(bill.paid_amount), str(bill.outstanding_amount)) == (
        "part_paid", "10000.0000", "4904.0000")
    assert bill.capabilities["record_payment"].allowed
    with pytest.raises(ValidationFailed) as over:
        _pay(w, ANANYA, ("bill", bill_id, "4904.01"))
    assert _codes(over) == ["exceeds_outstanding"]
    second = _pay(w, ANANYA, ("bill", bill_id, "4904"), mode="cheque", reference="CHQ 000123")
    assert second.payment_number == "VP-2026-0002"
    with w.uow(ANANYA) as uow:
        bill = matching.get_bill(uow, bill_id)
    assert (bill.payment_status, str(bill.outstanding_amount)) == ("paid", "0.0000")
    assert [(p.payment_number, p.mode, str(p.amount)) for p in bill.payments or []] == [
        ("VP-2026-0001", "bank_transfer", "10000.0000"), ("VP-2026-0002", "cheque", "4904.0000")]
    assert bill.capabilities["record_payment"].reason_code == "paid"
    [event, _] = sorted(_events(w, "procurement.payment.recorded"), key=lambda e: e.payload["payment_number"])
    assert {k: v for k, v in event.payload.items() if k != "origin"} == {
        "payment_id": str(first.id), "payment_number": "VP-2026-0001", "vendor_party_id": str(w.ref("KAVERI")),
        "vendor_bill_ids": [str(bill_id)], "purchase_order_ids": []}
    with w.uow(TARA) as uow:  # purchasing reads payments too
        tara_view = matching.get_bill(uow, bill_id)
    assert tara_view.payment_status == "paid" and len(tara_view.payments or []) == 2
    assert w.po(po_id).status == "received"


def test_payment_rules(pql_world: PqlWorld) -> None:
    w = pql_world
    _po_id, bill_id = _handed_off_bill(w, "KTS/2301")
    # a bill not yet handed off cannot be paid
    open_po = _create(w)
    _issue(w, open_po)
    w.receive(open_po, (1, "48", None))
    unapproved = w.bill(open_po, "KTS/2302", (1, "48", "310.5"))
    with pytest.raises(Conflict) as not_approved:
        _pay(w, ANANYA, ("bill", unapproved.id, "100"))
    assert not_approved.value.code == "bill_not_approved"
    # the parts must add up; the date is never in the future; each target once; purchasing and sales cannot pay
    with pytest.raises(ValidationFailed) as mismatch:
        _pay(w, ANANYA, ("bill", bill_id, "100"), amount="150")
    assert _codes(mismatch) == ["allocation_mismatch"]
    with pytest.raises(ValidationFailed) as future:
        _pay(w, ANANYA, ("bill", bill_id, "100"), payment_date=w.ctx.clock.now().date() + timedelta(days=2))
    assert _codes(future) == ["payment_date_in_future"]
    with pytest.raises(ValidationFailed) as twice:
        _pay(w, ANANYA, ("bill", bill_id, "100"), ("bill", bill_id, "100"))
    assert _codes(twice) == ["duplicate_allocation"]
    for person in (TARA, MEERA):
        with pytest.raises(Forbidden):
            _pay(w, person, ("bill", bill_id, "100"))
    with pytest.raises(ValidationFailed) as entity:
        _pay(w, ANANYA, ("bill", bill_id, "100"), billing_entity_code="NOPE")
    assert _codes(entity) == ["unknown_billing_entity"]
    assert _events(w, "procurement.payment.recorded") == []


def test_advance_on_an_order(pql_world: PqlWorld) -> None:
    w = pql_world
    draft = _create(w)
    with pytest.raises(Conflict) as on_draft:
        _pay(w, ANANYA, ("po", draft, "1000"))
    assert on_draft.value.code == "invalid_status"
    po_id = _create(w, entity=PANELART)  # INR 14,904.0000
    _issue(w, po_id)
    advance = _pay(w, SAHIL, ("po", po_id, "5000"), mode="upi")
    assert advance.billing_entity is not None and advance.billing_entity.code == PANELART
    assert advance.allocations[0].purchase_order is not None and advance.allocations[0].purchase_order.id == po_id
    with pytest.raises(ValidationFailed) as beyond:
        _pay(w, SAHIL, ("po", po_id, "9904.01"))
    assert _codes(beyond) == ["exceeds_order_total"]
    with w.uow(SAHIL) as uow:
        detail = purchase_orders.get_purchase_order(uow, po_id)
    assert str(detail.advance_paid_amount) == "5000.0000" and detail.capabilities["record_advance"].allowed
    with w.uow(MEERA) as uow:  # sales may not read payments (and not this order either)
        assert not uow.actor.can("procurement.payment.read")
    [event] = _events(w, "procurement.payment.recorded")
    assert event.payload["purchase_order_ids"] == [str(po_id)] and event.payload["vendor_bill_ids"] == []


def test_payables_by_step_entity_and_vendor(pql_world: PqlWorld) -> None:
    w = pql_world
    _po1, to_pay = _handed_off_bill(w, "KTS/2401")
    _po2, part = _handed_off_bill(w, "KTS/2402", entity=PANELART)
    _po3, paid = _handed_off_bill(w, "KTS/2403")
    open_po = _create(w)
    _issue(w, open_po)
    w.receive(open_po, (1, "48", None))
    w.bill(open_po, "KTS/2404", (1, "48", "310.5"))  # matched, not handed off: to approve
    _pay(w, ANANYA, ("bill", part, "4000"))
    _pay(w, ANANYA, ("bill", paid, "14904"))
    advance_po = _create(w)
    _issue(w, advance_po)
    _pay(w, ANANYA, ("po", advance_po, "2500"))
    w.at(w.ctx.clock.now() + timedelta(days=6))

    with w.uow(TARA) as uow:  # purchasing reads payables
        page = payments.payables(uow, step="to_pay")
    counts = {s.step: s.count for s in page.steps}
    assert counts == {"to_approve": 1, "to_pay": 1, "part_paid": 1, "paid": 1, "advances": 1}
    [row] = page.items
    assert (row.id, row.bill_number, row.age_days, str(row.outstanding_amount)) == (to_pay, "KTS/2401", 6, "14904.0000")
    assert row.billing_entity is not None and row.billing_entity.code == CROWN
    assert not row.capabilities["record_payment"].allowed  # purchasing does not pay
    totals = {s.step: [(t.currency, str(t.amount)) for t in s.totals] for s in page.steps}
    assert totals["part_paid"] == [("INR", "10904.0000")] and totals["paid"] == [("INR", "14904.0000")]
    assert totals["advances"] == [("INR", "2500.0000")] and totals["to_approve"] == [("INR", "14904.0000")]

    with w.uow(ANANYA) as uow:
        part_page = payments.payables(uow, step="part_paid")
        panel = payments.payables(uow, step="part_paid", billing_entity_code=PANELART)
        crown = payments.payables(uow, step="part_paid", billing_entity_code=CROWN)
        advances = payments.payables(uow, step="advances")
        approve = payments.payables(uow, step="to_approve")
        other_vendor = payments.payables(uow, step="to_pay", vendor_party_id=w.ref("NORDHAUS"))
    assert [r.id for r in part_page.items] == [part] and part_page.items[0].capabilities["record_payment"].allowed
    assert part_page.items[0].last_payment_number is not None
    assert panel.total == 1 and crown.total == 0
    assert {s.step: s.count for s in crown.steps}["paid"] == 1
    [adv] = advances.items
    assert (adv.kind, adv.purchase_order.id, str(adv.paid_amount)) == ("advance", advance_po, "2500.0000")
    assert approve.items[0].bill_number == "KTS/2404" and not approve.items[0].capabilities["record_payment"].allowed
    assert other_vendor.total == 0
    with w.uow(MEERA) as uow, pytest.raises(Forbidden):
        payments.payables(uow)


def test_payment_rows_are_never_changed(pql_world: PqlWorld) -> None:
    from sqlalchemy.exc import DBAPIError

    from app.modules.procurement.models import VendorPayment

    w = pql_world
    _po_id, bill_id = _handed_off_bill(w, "KTS/2501")
    paid = _pay(w, ANANYA, ("bill", bill_id, "100"))
    with pytest.raises((DBAPIError, AppError)), w.uow(ANANYA) as uow:
        row = uow.session.get(VendorPayment, paid.id)
        assert row is not None
        row.reference = "changed"
        uow.flush()


def test_po_transition_keeps_entity(pql_world: PqlWorld) -> None:
    w = pql_world
    po_id = _create(w, entity=PANELART)
    with w.uow(TARA) as uow:
        po = uow.session.get(PurchaseOrder, po_id)
        assert po is not None
        purchase_orders.transition(uow, po_id, PoTransition(action="submit", expected_version=po.version))
    assert w.po(po_id).billing_entity_code == PANELART
