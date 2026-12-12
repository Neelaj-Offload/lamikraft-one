"""The GST split of one invoice, from its data: the supplier's state, the customer's state and country, the line taxes.

- Supplier state: the invoice branch's ``state_code`` (a code, an abbreviation or a name), else the branch GSTIN, else
  the company GSTIN (``company_identity.gstin``), first two digits.
- Customer state: the customer's GSTIN (first two digits) from the billing snapshot, else the billing address state
  (``region``). Customer country: the billing address country, else the party's country.
- ``store`` writes the split in the issue transaction **before** the status changes (lines of an issued document are
  frozen by trigger); ``read`` returns the stored split, or for a draft (and for invoices issued before the split
  existed) what issue would store with today's data.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from app.modules.finance import common as c
from app.modules.finance import gst
from app.modules.finance.models import Invoice, InvoiceLine
from app.modules.finance.schemas import GstSplitRead
from app.platform.uow import UnitOfWork


def supplier_state(uow: UnitOfWork, inv: Invoice) -> str | None:
    from app.platform.org.models import Branch
    from app.platform.org.service import stored_or_default

    if inv.branch_id is not None:
        branch = uow.session.get(Branch, inv.branch_id)
        if branch is not None:
            code = gst.state_code(branch.state_code) or gst.state_from_gstin(branch.gstin)
            if code:
                return code
    ident = stored_or_default(uow, "company_identity").model_dump(mode="json")
    return gst.state_from_gstin(ident.get("gstin"))


def customer_state(snapshot: dict[str, Any]) -> str | None:
    for t in snapshot.get("tax_ids") or []:
        if str(t.get("scheme") or "").lower() == "gstin":
            code = gst.state_from_gstin(str(t.get("value") or ""))
            if code:
                return code
    return gst.state_code(snapshot.get("state"))


def customer_gstin(snapshot: dict[str, Any]) -> str | None:
    for t in snapshot.get("tax_ids") or []:
        if str(t.get("scheme") or "").lower() == "gstin" and t.get("value"):
            return str(t["value"])
    return None


def customer_country(snapshot: dict[str, Any]) -> str | None:
    return snapshot.get("address_country_code") or snapshot.get("country_code")


def decide(uow: UnitOfWork, inv: Invoice, snapshot: dict[str, Any]) -> gst.PlaceOfSupply:
    from app.modules.finance import series

    return gst.place_of_supply(
        supplier_state=supplier_state(uow, inv),
        customer_country=customer_country(snapshot),
        customer_state=customer_state(snapshot),
        missing_state_treatment=series.current(uow).missing_state_treatment,
    )


def store(uow: UnitOfWork, inv: Invoice, lines: list[InvoiceLine]) -> None:
    """Write the split on the invoice and its lines (call before the status turns ``issued``)."""
    pos = decide(uow, inv, inv.billing_snapshot or {})
    parts, total = gst.split_lines([ln.tax_amount for ln in lines], pos.treatment, inv.currency)
    for ln, part in zip(lines, parts, strict=True):
        ln.cgst_amount = part.cgst if part else None
        ln.sgst_amount = part.sgst if part else None
        ln.igst_amount = part.igst if part else None
    inv.gst_treatment = pos.treatment.value
    inv.supplier_state_code = pos.supplier_state
    inv.place_of_supply_code = pos.place_of_supply
    inv.cgst_amount = total.cgst if total else None
    inv.sgst_amount = total.sgst if total else None
    inv.igst_amount = total.igst if total else None
    inv.gst_flags = list(pos.flags)


def line_splits(uow: UnitOfWork, inv: Invoice, lines: list[InvoiceLine]) -> dict[Any, gst.TaxSplit | None]:
    """Per line id: the stored split, or the live one (drafts, invoices issued before the split existed)."""
    if inv.gst_treatment is not None:
        return {
            ln.id: (gst.TaxSplit(Decimal(ln.cgst_amount or 0), Decimal(ln.sgst_amount or 0), Decimal(ln.igst_amount or 0))
                    if ln.tax_amount is not None else None)
            for ln in lines
        }
    snapshot = inv.billing_snapshot if inv.status == c.ISSUED else _fresh_snapshot(uow, inv)
    pos = decide(uow, inv, snapshot or {})
    parts, _ = gst.split_lines([ln.tax_amount for ln in lines], pos.treatment, inv.currency)
    return {ln.id: p for ln, p in zip(lines, parts, strict=True)}


def _fresh_snapshot(uow: UnitOfWork, inv: Invoice) -> dict[str, Any]:
    from app.modules.finance import gate

    return gate.billing_snapshot(uow, inv.party_id) or dict(inv.billing_snapshot or {})


def read(uow: UnitOfWork, inv: Invoice, lines: list[InvoiceLine]) -> GstSplitRead:
    cur = inv.currency
    if inv.gst_treatment is not None:
        return GstSplitRead(
            treatment=inv.gst_treatment,  # type: ignore[arg-type]
            supplier_state_code=inv.supplier_state_code, supplier_state=gst.state_name(inv.supplier_state_code),
            place_of_supply_code=inv.place_of_supply_code, place_of_supply=gst.state_name(inv.place_of_supply_code),
            cgst=c.money(inv.cgst_amount, cur), sgst=c.money(inv.sgst_amount, cur), igst=c.money(inv.igst_amount, cur),
            flags=list(inv.gst_flags or []), stored=True,
        )
    snapshot = inv.billing_snapshot if inv.status == c.ISSUED else _fresh_snapshot(uow, inv)
    pos = decide(uow, inv, snapshot or {})
    _, total = gst.split_lines([ln.tax_amount for ln in lines], pos.treatment, cur)
    return GstSplitRead(
        treatment=pos.treatment.value,  # type: ignore[arg-type]
        supplier_state_code=pos.supplier_state, supplier_state=gst.state_name(pos.supplier_state),
        place_of_supply_code=pos.place_of_supply, place_of_supply=gst.state_name(pos.place_of_supply),
        cgst=c.money(total.cgst, cur) if total else None, sgst=c.money(total.sgst, cur) if total else None,
        igst=c.money(total.igst, cur) if total else None, flags=list(pos.flags), stored=False,
    )
