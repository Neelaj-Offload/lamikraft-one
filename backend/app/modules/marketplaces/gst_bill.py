"""The company's own GST bill for a registered buyer of a marketplace order (meeting of 2026-12-08).

Marketplaces bill every order themselves, and an unregistered buyer needs nothing more. A registered (GST) buyer, about
1 in 100, gets the company's bill instead, raised in the ERP so it follows Tally's invoice series (the finance
``finance_invoicing`` setting) and lands in the monthly Tally CSV with the buyer's GSTIN.

``raise_gst_bill`` finds the buyer by GSTIN (one live party per GSTIN) or adds them as a domestic customer, then opens a
**draft** finance invoice with the order's lines at the taxable prices entered (marketplace orders carry no price): the
finance team checks, approves and issues it as any other invoice; the GST split comes from the buyer's GSTIN on issue.
The order keeps the invoice's id, so it is billed once; a cancelled bill frees the order for a new one. Needs
``finance.invoice.create`` (the finance team), plus reading the channel and adding a party when the buyer is new.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select

from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.money import DecimalStr
from app.modules.catalogue.models import Product
from app.modules.marketplaces.models import MarketplaceChannel, MarketplaceOrder
from app.platform.uow import UnitOfWork

READ = "marketplaces.channel.read"
INVOICE_CREATE = "finance.invoice.create"
GSTIN = r"^[0-9]{2}[A-Z0-9]{13}$"
#: finance invoice statuses that keep an order billed (a cancelled one does not)
LIVE_INVOICE = ("draft", "pending_approval", "approved", "issued")


class GstBillLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: the order line, counted from 0 in the order's own order
    index: int = Field(ge=0, le=499)
    #: taxable price per unit, before GST (the GST is added on issue from the buyer's GSTIN)
    unit_price: DecimalStr = Field(gt=Decimal(0))


class GstBillCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    buyer_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    #: upper-cased and stripped of spaces before the format check, so "27aabc u9603r1zm" is accepted
    gstin: Annotated[str, BeforeValidator(lambda v: "".join(str(v).split()).upper()), StringConstraints(pattern=GSTIN)]
    address_line: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] | None = None
    city: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    state: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    postal_code: Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None = None
    #: one taxable price per billed line; every mapped line of the order must be priced
    lines: list[GstBillLine] = Field(min_length=1, max_length=500)


class GstBillRead(BaseModel):
    order_id: uuid.UUID
    invoice_id: uuid.UUID
    invoice_path: str
    party_id: uuid.UUID
    #: true when the buyer was added as a new customer
    party_created: bool


def _invalid(loc: list[str | int], code: str, msg: str) -> ValidationFailed:
    return ValidationFailed(errors=[{"loc": ["body", *loc], "msg": msg, "code": code}])


def _live_bill(uow: UnitOfWork, invoice_id: uuid.UUID | None) -> bool:
    if invoice_id is None:
        return False
    from app.modules.finance.models import Invoice

    status = uow.session.scalar(select(Invoice.status).where(Invoice.id == invoice_id,
                                                             Invoice.company_id == uow.actor.company_id))
    return status in LIVE_INVOICE


def _buyer(uow: UnitOfWork, data: GstBillCreate) -> tuple[uuid.UUID, bool]:
    """The live party holding this GSTIN, or a new domestic customer with it."""
    from app.modules.parties import service as parties
    from app.modules.parties.models import PartyTaxIdentifier
    from app.modules.parties.schemas import (
        AddressIn,
        AddressKind,
        PartyCreate,
        PartyRole,
        TaxIdentifierIn,
        TaxScheme,
    )

    found = uow.session.scalar(select(PartyTaxIdentifier.party_id).where(
        PartyTaxIdentifier.company_id == uow.actor.company_id, PartyTaxIdentifier.scheme == TaxScheme.GSTIN.value,
        func.upper(PartyTaxIdentifier.value) == data.gstin, PartyTaxIdentifier.archived_at.is_(None)))
    if found is not None:
        return found, False
    address = [AddressIn(kind=AddressKind.BILLING, line1=data.address_line, city=data.city, region=data.state,
                         postal_code=data.postal_code, country_code="IN")] if data.address_line else []
    created = parties.create_party(uow, PartyCreate(
        legal_name=data.buyer_name, country_code="IN", default_currency="INR", roles=[PartyRole.CUSTOMER],
        market="domestic", addresses=address,
        tax_identifiers=[TaxIdentifierIn(scheme=TaxScheme.GSTIN, value=data.gstin, country_code="IN")],
    ), origin="marketplace_gst_bill")
    return created.id, True


def raise_gst_bill(uow: UnitOfWork, order_id: uuid.UUID, data: GstBillCreate) -> GstBillRead:
    from app.modules.finance import invoices
    from app.modules.finance.schemas import InvoiceCreate, InvoiceLineIn

    uow.actor.require(READ)
    uow.actor.require(INVOICE_CREATE)
    row = uow.session.execute(
        select(MarketplaceOrder, MarketplaceChannel.name).join(
            MarketplaceChannel, MarketplaceChannel.id == MarketplaceOrder.channel_id)
        .where(MarketplaceOrder.id == order_id, MarketplaceOrder.company_id == uow.actor.company_id)
        .with_for_update(of=MarketplaceOrder)).first()
    if row is None:
        raise NotFound(code="not_found", resource_type="marketplaces.order")
    order, channel_name = row
    if order.status != "posted":
        raise Conflict("Only an order whose stock was posted can be billed", code="order_not_posted")
    if _live_bill(uow, order.invoice_id):
        raise Conflict("This order already has a GST bill; cancel it before raising another", code="already_billed")

    priced = {line.index: line.unit_price for line in data.lines}
    if len(priced) != len(data.lines):
        raise _invalid(["lines"], "duplicate_line", "Each order line is priced once")
    billed: list[tuple[dict, Decimal]] = []
    for index, line in enumerate(order.lines):
        if not line.get("product_id"):
            continue  # an unmapped SKU never posted stock; nothing to bill
        if index not in priced:
            raise _invalid(["lines"], "line_unpriced", f"Enter the price before GST for {line.get('sku')}")
        billed.append((line, Decimal(priced.pop(index))))
    if priced:
        raise _invalid(["lines", next(iter(priced))], "unknown_line", "The order has no such line to bill")

    products = {p.id: p for p in uow.session.scalars(select(Product).where(
        Product.id.in_([uuid.UUID(str(line["product_id"])) for line, _price in billed])))}
    party_id, created = _buyer(uow, data)
    invoice = invoices.create_invoice(uow, InvoiceCreate(
        party_id=party_id, currency="INR",
        customer_reference=f"{channel_name} {order.external_order_id}"[:120],
        notes=f"GST bill for {channel_name} order {order.external_order_id} (the marketplace billed the order; "
              "the buyer is registered)."[:2000],
        lines=[InvoiceLineIn(
            description=(line.get("title") or product.product_name)[:500],
            quantity=Decimal(str(line["quantity"])),
            uom_code=(product.stock_uom_code or product.unit_of_sale or "pcs")[:16],
            unit_price=price,
            hsn_sac=product.hsn_sac,
            product_id=product.id,
        ) for line, price in billed for product in [products[uuid.UUID(str(line["product_id"]))]]],
    ))
    order.invoice_id = invoice.id
    order.updated_at = uow.now()
    uow.flush()
    return GstBillRead(order_id=order.id, invoice_id=invoice.id, invoice_path=f"/finance/invoices/{invoice.id}",
                       party_id=party_id, party_created=created)
