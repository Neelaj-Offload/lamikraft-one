"""Vendor payments and payables (December 2026 scope, L4).

A vendor payment (``VP-YYYY-NNNN``) records money paid to one vendor from one billing entity, on a date that is
never in the future, in one currency. It is split into allocations, each to exactly one target:
- a vendor bill that was handed off (approved for payment), up to what is still outstanding on it;
- a purchase order, as an advance before the bill, up to the order total less earlier advances.
The allocations add up to the payment amount. A recorded payment is never changed (append-only tables). Each bill's
``paid_amount`` and ``payment_status`` (unpaid, part_paid, paid) follow from its allocations and are updated under the
bill's row lock in the same transaction. ``procurement.payment.recorded`` carries ids only.

``payment.record`` and ``payment.read`` are company-scope keys that cover the bills and orders they pay: management
records payments without holding ``procurement.vendor_bill.read``, so bills are read here directly (company filter
and row-level security), never through the vendor-bill scope.

Payables (``GET /procurement/payables``) put every bill on one step: to approve (recorded, not yet handed off), to pay
(handed off, nothing paid, with its age in days), part paid, paid; advances are a fifth list. Filters: billing entity
(the purchase order's) and vendor.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, select

from app.core.errors import Conflict
from app.modules.procurement import billing
from app.modules.procurement import events as ev
from app.modules.procurement.common import (
    ZERO,
    business_date,
    cap,
    invalid,
    money4,
    party_briefs,
    require_vendor,
    user_briefs,
)
from app.modules.procurement.enums import BillPaymentStatus, PayableStep, VendorBillStatus
from app.modules.procurement.models import PurchaseOrder, VendorBill, VendorPayment, VendorPaymentAllocation
from app.modules.procurement.policies import PAYMENT_CREATE, PAYMENT_READ
from app.modules.procurement.schemas import (
    BillPaymentRead,
    CurrencyTotal,
    DocLink,
    PayableRow,
    PayablesPage,
    PaymentAllocationRead,
    StepSummary,
    VendorPaymentCreate,
    VendorPaymentRead,
)
from app.platform.uow import UnitOfWork

B = VendorBillStatus
S = BillPaymentStatus
Step = PayableStep
A = VendorPaymentAllocation
#: recorded but not yet approved for payment (matched bills still wait for the hand-off)
TO_APPROVE = (B.DRAFT.value, B.MATCHED.value, B.MISMATCH.value)


def po_path(po_id: uuid.UUID) -> str:
    return f"/operations/purchasing/orders/{po_id}"


def bill_path(bill: VendorBill) -> str:
    return f"/operations/purchasing/orders/{bill.purchase_order_id}?view=bills#bill-{bill.id}"


def status_for(paid: Decimal, total: Decimal) -> str:
    if paid <= 0:
        return S.UNPAID.value
    return S.PAID.value if paid >= total else S.PART_PAID.value


def advance_paid(uow: UnitOfWork, po_id: uuid.UUID) -> Decimal:
    return Decimal(
        uow.session.scalar(
            select(func.coalesce(func.sum(A.amount), 0)).where(
                A.company_id == uow.actor.company_id, A.purchase_order_id == po_id
            )
        )
        or 0
    )


def _bills(uow: UnitOfWork, ids: Sequence[uuid.UUID], *, for_update: bool = False) -> dict[uuid.UUID, VendorBill]:
    if not ids:
        return {}
    stmt = (
        select(VendorBill)
        .where(VendorBill.company_id == uow.actor.company_id, VendorBill.id.in_(sorted(set(ids))))
        .order_by(VendorBill.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return {b.id: b for b in uow.session.scalars(stmt)}


def _orders(uow: UnitOfWork, ids: Sequence[uuid.UUID], *, for_update: bool = False) -> dict[uuid.UUID, PurchaseOrder]:
    if not ids:
        return {}
    stmt = (
        select(PurchaseOrder)
        .where(PurchaseOrder.company_id == uow.actor.company_id, PurchaseOrder.id.in_(sorted(set(ids))))
        .order_by(PurchaseOrder.id)
    )
    if for_update:
        stmt = stmt.with_for_update()
    return {p.id: p for p in uow.session.scalars(stmt)}


# ---- record ------------------------------------------------------------------------------------------------------------
def record_payment(uow: UnitOfWork, data: VendorPaymentCreate) -> VendorPayment:
    from app.modules.procurement.purchase_orders import ADVANCE_STATUSES

    uow.actor.require(PAYMENT_CREATE)
    vendor = require_vendor(uow, data.vendor_party_id)
    today = business_date(uow)
    paid_on = data.payment_date or today
    if paid_on > today:
        raise invalid("A payment cannot be dated in the future", ["payment_date"], "payment_date_in_future")

    seen: set[uuid.UUID] = set()
    for i, al in enumerate(data.allocations):
        target = al.vendor_bill_id or al.purchase_order_id
        if (al.vendor_bill_id is None) == (al.purchase_order_id is None) or target is None:
            raise invalid(
                "Apply each part to one vendor bill or one purchase order",
                ["allocations", i],
                "allocation_target_required",
            )
        if target in seen:
            raise invalid("Each bill or order appears once", ["allocations", i], "duplicate_allocation")
        seen.add(target)

    # lock order: purchase orders, then bills (each by id)
    bill_ids = [al.vendor_bill_id for al in data.allocations if al.vendor_bill_id is not None]
    bills_probe = _bills(uow, bill_ids)
    orders = _orders(
        uow,
        [al.purchase_order_id for al in data.allocations if al.purchase_order_id is not None]
        + [b.purchase_order_id for b in bills_probe.values()],
        for_update=True,
    )
    bills = _bills(uow, bill_ids, for_update=True)

    currencies: set[str] = set()
    total = ZERO
    for i, al in enumerate(data.allocations):
        loc: list[str | int] = ["allocations", i]
        amount = Decimal(al.amount)
        total += amount
        if al.vendor_bill_id is not None:
            bill = bills.get(al.vendor_bill_id)
            if bill is None:
                raise invalid("This vendor bill was not found", [*loc, "vendor_bill_id"], "not_found")
            if bill.vendor_party_id != vendor.id:
                raise invalid("The bill is from another vendor", [*loc, "vendor_bill_id"], "allocation_vendor_mismatch")
            if bill.status != B.HANDED_OFF.value:
                raise Conflict(
                    "Only a bill handed to finance can be paid", code="bill_not_approved", bill_status=bill.status
                )
            rest = Decimal(bill.total_amount) - Decimal(bill.paid_amount)
            if amount > rest:
                raise invalid(
                    f"More than is still owed on bill {bill.bill_number}", [*loc, "amount"], "exceeds_outstanding"
                )
            currencies.add(bill.currency)
        else:
            assert al.purchase_order_id is not None  # noqa: S101 - checked above
            po = orders.get(al.purchase_order_id)
            if po is None:
                raise invalid("This purchase order was not found", [*loc, "purchase_order_id"], "not_found")
            if po.vendor_party_id != vendor.id:
                raise invalid(
                    "The order is to another vendor", [*loc, "purchase_order_id"], "allocation_vendor_mismatch"
                )
            if po.status not in ADVANCE_STATUSES:
                raise Conflict(
                    "Advances are paid on approved orders that are still open",
                    code="invalid_status",
                    current_status=po.status,
                )
            room = Decimal(po.total_amount) - advance_paid(uow, po.id)
            if amount > room:
                raise invalid(
                    f"More than the rest of {po.po_number}'s total", [*loc, "amount"], "exceeds_order_total"
                )
            currencies.add(po.currency)
    if len(currencies) != 1:
        raise invalid("All parts of a payment are in one currency", ["allocations"], "currency_mismatch")
    if total != Decimal(data.amount):
        raise invalid("The parts must add up to the amount paid", ["amount"], "allocation_mismatch")

    if data.billing_entity_code is not None:
        entity = billing.resolve_code(uow, data.billing_entity_code)
    else:
        first = data.allocations[0]
        first_po = (
            orders.get(first.purchase_order_id)
            if first.purchase_order_id is not None
            else orders.get(bills[first.vendor_bill_id].purchase_order_id)  # type: ignore[index]
        )
        entity = (
            first_po.billing_entity_code
            if first_po is not None and first_po.billing_entity_code is not None
            else billing.resolve_code(uow, None)
        )

    payment = VendorPayment(
        id=uuid.uuid7(),
        company_id=uow.actor.company_id,
        payment_number="VP",
        vendor_party_id=vendor.id,
        billing_entity_code=entity,
        payment_date=paid_on,
        amount=Decimal(data.amount),
        currency=currencies.pop(),
        mode=data.mode.value,
        reference=data.reference,
        note=data.note,
    )
    payment.payment_number = uow.allocate_number(
        "procurement.vendor_payment",
        document_date=paid_on,
        resource_type="procurement.payment",
        resource_id=payment.id,
    )
    uow.add(payment)
    uow.flush()
    for al in data.allocations:
        uow.add(
            VendorPaymentAllocation(
                id=uuid.uuid7(),
                company_id=uow.actor.company_id,
                payment_id=payment.id,
                vendor_bill_id=al.vendor_bill_id,
                purchase_order_id=al.purchase_order_id,
                amount=Decimal(al.amount),
            )
        )
        if al.vendor_bill_id is not None:
            bill = bills[al.vendor_bill_id]
            bill.paid_amount = Decimal(bill.paid_amount) + Decimal(al.amount)
            bill.payment_status = status_for(Decimal(bill.paid_amount), Decimal(bill.total_amount))
    uow.flush()
    uow.emit(
        ev.PAYMENT_RECORDED,
        aggregate_id=payment.id,
        aggregate_version=1,
        payload={
            "payment_id": str(payment.id),
            "payment_number": payment.payment_number,
            "vendor_party_id": str(vendor.id),
            "vendor_bill_ids": [str(i) for i in sorted({b for b in bill_ids})],
            "purchase_order_ids": sorted(
                str(al.purchase_order_id) for al in data.allocations if al.purchase_order_id is not None
            ),
        },
    )
    uow.audit(
        "procurement.payment.create",
        resource_type="procurement.payment",
        resource_id=payment.id,
        resource_label=payment.payment_number,
        details={
            "vendor": vendor.display_name,
            "bills": sorted(bills[b].bill_number for b in bill_ids),
            "orders": sorted(orders[al.purchase_order_id].po_number for al in data.allocations
                             if al.purchase_order_id is not None),
        },
    )
    return payment


# ---- reads -------------------------------------------------------------------------------------------------------------
def read_payment(uow: UnitOfWork, payment: VendorPayment) -> VendorPaymentRead:
    allocations = list(
        uow.session.scalars(select(A).where(A.payment_id == payment.id).order_by(A.created_at, A.id))
    )
    bills = _bills(uow, [a.vendor_bill_id for a in allocations if a.vendor_bill_id])
    orders = _orders(
        uow,
        [a.purchase_order_id for a in allocations if a.purchase_order_id]
        + [b.purchase_order_id for b in bills.values()],
    )
    users = user_briefs(uow, [payment.created_by])
    return VendorPaymentRead(
        id=payment.id,
        payment_number=payment.payment_number,
        vendor=party_briefs(uow, [payment.vendor_party_id])[payment.vendor_party_id],
        billing_entity=billing.brief(billing.entities(uow), payment.billing_entity_code),
        payment_date=payment.payment_date,
        amount=money4(payment.amount),
        currency=payment.currency,
        mode=payment.mode,  # type: ignore[arg-type]
        reference=payment.reference,
        note=payment.note,
        recorded_by=users.get(payment.created_by) if payment.created_by else None,
        recorded_at=payment.created_at,
        allocations=[
            PaymentAllocationRead(
                id=a.id,
                amount=money4(a.amount),
                vendor_bill=DocLink(
                    id=bills[a.vendor_bill_id].id,
                    number=bills[a.vendor_bill_id].bill_number,
                    status=bills[a.vendor_bill_id].payment_status,
                    path=bill_path(bills[a.vendor_bill_id]),
                )
                if a.vendor_bill_id
                else None,
                purchase_order=DocLink(
                    id=orders[a.purchase_order_id].id,
                    number=orders[a.purchase_order_id].po_number,
                    status=orders[a.purchase_order_id].status,
                    path=po_path(a.purchase_order_id),
                )
                if a.purchase_order_id
                else None,
            )
            for a in allocations
        ],
    )


def get_payment(uow: UnitOfWork, payment_id: uuid.UUID) -> VendorPaymentRead:
    return read_payment(uow, uow.repo(VendorPayment).get(payment_id))


def bill_payments(uow: UnitOfWork, bill_id: uuid.UUID) -> list[BillPaymentRead] | None:
    """The payments applied to a bill, or None when the actor may not read payments."""
    if not uow.actor.can(PAYMENT_READ):
        return None
    rows = uow.session.execute(
        select(VendorPayment, A.amount)
        .join(A, A.payment_id == VendorPayment.id)
        .where(A.company_id == uow.actor.company_id, A.vendor_bill_id == bill_id)
        .order_by(VendorPayment.payment_date, VendorPayment.payment_number)
    ).all()
    return [
        BillPaymentRead(
            payment_id=p.id,
            payment_number=p.payment_number,
            payment_date=p.payment_date,
            mode=p.mode,  # type: ignore[arg-type]
            reference=p.reference,
            amount=money4(amount),
        )
        for p, amount in rows
    ]


# ---- payables ----------------------------------------------------------------------------------------------------------
def _bill_step(step: PayableStep) -> Any:
    if step is Step.TO_APPROVE:
        return VendorBill.status.in_(TO_APPROVE)
    if step is Step.TO_PAY:
        return and_(VendorBill.status == B.HANDED_OFF.value, VendorBill.payment_status == S.UNPAID.value)
    if step is Step.PART_PAID:
        return and_(VendorBill.status == B.HANDED_OFF.value, VendorBill.payment_status == S.PART_PAID.value)
    return and_(VendorBill.status == B.HANDED_OFF.value, VendorBill.payment_status == S.PAID.value)


def _figure(step: PayableStep) -> Any:
    """What the step's totals add up: outstanding while money is owed, paid once paid, the bill total before."""
    if step in (Step.TO_PAY, Step.PART_PAID):
        return VendorBill.total_amount - VendorBill.paid_amount
    if step is Step.PAID:
        return VendorBill.paid_amount
    return VendorBill.total_amount


def _totals(rows: Sequence[Any]) -> list[CurrencyTotal]:
    return [CurrencyTotal(currency=c, amount=money4(a)) for c, a in sorted((r[0], r[1]) for r in rows)]


def payables(
    uow: UnitOfWork,
    *,
    step: PayableStep = Step.TO_PAY,
    billing_entity_code: str | None = None,
    vendor_party_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> PayablesPage:
    uow.actor.require(PAYMENT_READ)
    step = PayableStep(step)
    company = uow.actor.company_id
    po_filters: list[Any] = [PurchaseOrder.company_id == company]
    if billing_entity_code is not None:
        po_filters.append(PurchaseOrder.billing_entity_code == billing_entity_code)
    if vendor_party_id is not None:
        po_filters.append(PurchaseOrder.vendor_party_id == vendor_party_id)
    bill_base: list[Any] = [VendorBill.company_id == company, VendorBill.status != B.CANCELLED.value, *po_filters]
    advance_base: list[Any] = [A.company_id == company, A.purchase_order_id.is_not(None), *po_filters]

    summaries: list[StepSummary] = []
    for s in Step:
        if s is Step.ADVANCES:
            stmt = (
                select(PurchaseOrder.currency, func.sum(A.amount), func.count(A.id))
                .join(PurchaseOrder, PurchaseOrder.id == A.purchase_order_id)
                .where(*advance_base)
                .group_by(PurchaseOrder.currency)
            )
        else:
            stmt = (
                select(VendorBill.currency, func.sum(_figure(s)), func.count(VendorBill.id))
                .join(PurchaseOrder, PurchaseOrder.id == VendorBill.purchase_order_id)
                .where(*bill_base, _bill_step(s))
                .group_by(VendorBill.currency)
            )
        rows = uow.session.execute(stmt).all()
        summaries.append(StepSummary(step=s, count=sum(int(r[2]) for r in rows), totals=_totals(rows)))

    configured = billing.entities(uow)
    today = business_date(uow)
    can_record = uow.actor.can(PAYMENT_CREATE)
    items: list[PayableRow] = []
    if step is Step.ADVANCES:
        total = next(x.count for x in summaries if x.step is Step.ADVANCES)
        adv = uow.session.execute(
            select(A, VendorPayment, PurchaseOrder)
            .join(VendorPayment, VendorPayment.id == A.payment_id)
            .join(PurchaseOrder, PurchaseOrder.id == A.purchase_order_id)
            .where(*advance_base)
            .order_by(VendorPayment.payment_date.desc(), VendorPayment.payment_number.desc(), A.id)
            .limit(limit)
            .offset(offset)
        ).all()
        vendors = party_briefs(uow, [po.vendor_party_id for _a, _p, po in adv])
        for a, pay, po in adv:
            items.append(
                PayableRow(
                    kind="advance",
                    id=a.id,
                    step=Step.ADVANCES,
                    vendor=vendors[po.vendor_party_id],
                    billing_entity=billing.brief(configured, po.billing_entity_code),
                    purchase_order=DocLink(id=po.id, number=po.po_number, status=po.status, path=po_path(po.id)),
                    bill_number=None,
                    bill_date=None,
                    bill_status=None,
                    match_status=None,
                    age_days=None,
                    currency=po.currency,
                    total_amount=money4(a.amount),
                    paid_amount=money4(a.amount),
                    outstanding_amount=money4(ZERO),
                    payment_status=None,
                    last_payment_number=pay.payment_number,
                    last_payment_date=pay.payment_date,
                    path=po_path(po.id),
                    version=None,
                    capabilities={},
                )
            )
        return PayablesPage(items=items, total=total, limit=limit, offset=offset, steps=summaries)

    total = next(x.count for x in summaries if x.step is step)
    order = (
        [VendorBill.bill_date.desc(), VendorBill.id.desc()]
        if step is Step.PAID
        else [VendorBill.bill_date.asc(), VendorBill.id.asc()]
    )
    rows = uow.session.execute(
        select(VendorBill, PurchaseOrder)
        .join(PurchaseOrder, PurchaseOrder.id == VendorBill.purchase_order_id)
        .where(*bill_base, _bill_step(step))
        .order_by(*order)
        .limit(limit)
        .offset(offset)
    ).all()
    vendors = party_briefs(uow, [b.vendor_party_id for b, _po in rows])
    last = _last_payments(uow, [b.id for b, _po in rows])
    for bill, po in rows:
        outstanding = Decimal(bill.total_amount) - Decimal(bill.paid_amount)
        open_ = bill.status == B.HANDED_OFF.value and outstanding > 0
        pay_no, pay_date = last.get(bill.id, (None, None))
        items.append(
            PayableRow(
                kind="bill",
                id=bill.id,
                step=step,
                vendor=vendors[bill.vendor_party_id],
                billing_entity=billing.brief(configured, po.billing_entity_code),
                purchase_order=DocLink(id=po.id, number=po.po_number, status=po.status, path=po_path(po.id)),
                bill_number=bill.bill_number,
                bill_date=bill.bill_date,
                bill_status=bill.status,  # type: ignore[arg-type]
                match_status=bill.match_status,  # type: ignore[arg-type]
                age_days=(today - bill.bill_date).days,
                currency=bill.currency,
                total_amount=money4(bill.total_amount),
                paid_amount=money4(bill.paid_amount),
                outstanding_amount=money4(outstanding),
                payment_status=bill.payment_status,  # type: ignore[arg-type]
                last_payment_number=pay_no,
                last_payment_date=pay_date,
                path=bill_path(bill),
                version=bill.version,
                capabilities={
                    "record_payment": cap(
                        can_record and open_,
                        ("bill_not_approved" if bill.status != B.HANDED_OFF.value else "paid")
                        if can_record
                        else "permission_denied",
                    )
                },
            )
        )
    return PayablesPage(items=items, total=total, limit=limit, offset=offset, steps=summaries)


def _last_payments(uow: UnitOfWork, bill_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, tuple[str, date]]:
    if not bill_ids:
        return {}
    rows = uow.session.execute(
        select(A.vendor_bill_id, VendorPayment.payment_number, VendorPayment.payment_date)
        .join(VendorPayment, VendorPayment.id == A.payment_id)
        .where(A.company_id == uow.actor.company_id, A.vendor_bill_id.in_(list(bill_ids)))
        .order_by(VendorPayment.payment_date, VendorPayment.payment_number)
    ).all()
    out: dict[uuid.UUID, tuple[str, date]] = {}
    for bill_id, number_, paid_on in rows:
        out[bill_id] = (number_, paid_on)  # the latest wins
    return out


__all__ = [
    "advance_paid",
    "bill_payments",
    "get_payment",
    "payables",
    "read_payment",
    "record_payment",
    "status_for",
]
