"""Public reader for the finance profit and loss: vendor bills by month (``bill_date``) and vendor, net of tax
(``subtotal_amount``), in one currency. Bills are not categorised in procurement, so the vendor is the category.
Every bill counts except a cancelled one. Amounts in other currencies are counted, never converted.

A company-level aggregate: the caller authorises it (``finance.report.read``)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from app.modules.procurement.enums import VendorBillStatus
from app.modules.procurement.models import VendorBill
from app.platform.uow import UnitOfWork


@dataclass(frozen=True)
class VendorMonthTotal:
    month: str  # YYYY-MM
    vendor_party_id: uuid.UUID
    vendor_name: str
    amount: Decimal


@dataclass(frozen=True)
class VendorBillTotals:
    currency: str
    rows: list[VendorMonthTotal] = field(default_factory=list)
    #: bills in the period in other currencies: currency -> count
    other_currencies: dict[str, int] = field(default_factory=dict)


def vendor_bill_totals(uow: UnitOfWork, date_from: date, date_to: date, currency: str) -> VendorBillTotals:
    from app.modules.parties.models import Party

    base = (VendorBill.company_id == uow.actor.company_id, VendorBill.status != VendorBillStatus.CANCELLED.value,
            VendorBill.bill_date >= date_from, VendorBill.bill_date <= date_to)
    month = func.to_char(VendorBill.bill_date, "YYYY-MM")
    rows = uow.session.execute(
        select(month, VendorBill.vendor_party_id, Party.display_name, func.sum(VendorBill.subtotal_amount))
        .join(Party, Party.id == VendorBill.vendor_party_id)
        .where(*base, VendorBill.currency == currency)
        .group_by(month, VendorBill.vendor_party_id, Party.display_name)
        .order_by(month, Party.display_name)
    ).all()
    others = uow.session.execute(
        select(VendorBill.currency, func.count()).where(*base, VendorBill.currency != currency).group_by(VendorBill.currency)
    ).all()
    return VendorBillTotals(
        currency=currency,
        rows=[VendorMonthTotal(month=m, vendor_party_id=v, vendor_name=n, amount=Decimal(a)) for m, v, n, a in rows],
        other_currencies={c: int(n) for c, n in others},
    )
