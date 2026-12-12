"""Job-work conversions (December scope L3): material sent out on a Job Work challan that the vendor converted.

A vendor (fabricator, CNC shop) receives boards on a Job Work challan; the stock sits in that vendor's holding location
(company-owned). What comes back unworked comes back on a Return challan. What the vendor *used* comes back as other
goods (received on an inward challan, a goods receipt or the vendor's delivery note), so the boards never return: this
command records that conversion against the receipt's reference.

- One conversion = one ``challans_conversion`` row (append-only) = one posting
  ``('challan', <conversion id>, 'consume')``: the vendor's holding -> production, using the lot and owner the issue
  movement put there. Challans issued before inventory go-live (no issue posting) record the figure only.
- Each line's ``converted_qty`` grows; returned + converted never exceeds the quantity sent. When nothing is still out,
  the challan closes itself (``challans.challan.closed``), as it does when the last return is issued.
- Needs ``challans.challan.transition`` on the challan (the same scope that closes it).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.core.errors import Conflict, ValidationFailed
from app.modules.challans import service
from app.modules.challans.common import idempotent
from app.modules.challans.models import Challan, ChallanConversion, ChallanLine
from app.modules.challans.schemas import (
    ChallanConversionCreate,
    ChallanDetail,
    ChallanStatus,
    ChallanType,
)
from app.platform.uow import UnitOfWork

RESOURCE = "challans.challan"


def record_conversion(uow: UnitOfWork, challan_id: uuid.UUID, data: ChallanConversionCreate) -> Challan:
    repo = uow.repo(Challan)
    challan = repo.get(challan_id, for_update=True, include_archived=False)
    if challan.challan_type != ChallanType.JOB_WORK.value:
        raise Conflict("Only job-work material can be recorded as converted", code="not_job_work")
    if challan.status != ChallanStatus.ISSUED.value:
        raise Conflict("Record conversions on an issued job-work challan", code="invalid_status")
    repo.require_action(challan, "transition")
    uow.expect_version(challan, data.expected_version)
    lines = {ln.id: ln for ln in uow.lock(ChallanLine, sorted({ln.line_id for ln in data.lines}))}
    wanted: dict[uuid.UUID, Decimal] = {}
    errors: list[dict[str, object]] = []
    for i, entry in enumerate(data.lines):
        line = lines.get(entry.line_id)
        if line is None or line.challan_id != challan.id:
            errors.append(
                {
                    "loc": ["body", "lines", i, "line_id"],
                    "msg": "not a line of this challan",
                    "code": "line_not_found",
                }
            )
            continue
        wanted[line.id] = wanted.get(line.id, Decimal(0)) + Decimal(entry.quantity)
    for i, entry in enumerate(data.lines):
        line = lines.get(entry.line_id)
        if line is not None and line.challan_id == challan.id and wanted[line.id] > service.outstanding(line):
            errors.append(
                {
                    "loc": ["body", "lines", i, "quantity"],
                    "msg": f"line {line.line_no} has {service.plain(service.outstanding(line))} still out",
                    "code": "excess_conversion",
                }
            )
    if errors:
        raise ValidationFailed("The conversion exceeds what is still out with the vendor", errors=errors)

    conversion_id = uuid.uuid7()
    posting_id = _post(uow, challan, conversion_id, lines, wanted, data.reference)
    now = uow.now()
    snapshot = []
    for line_id, qty in wanted.items():
        line = lines[line_id]
        line.converted_qty = Decimal(line.converted_qty or 0) + qty
        snapshot.append(
            {
                "line_id": str(line.id),
                "product_id": str(line.product_id) if line.product_id else None,
                "quantity": format(qty, "f"),
                "uom_code": line.uom_code,
            }
        )
    uow.add(
        ChallanConversion(
            id=conversion_id,
            company_id=uow.actor.company_id,
            challan_id=challan.id,
            reference=data.reference,
            note=data.note,
            posting_id=posting_id,
            lines=snapshot,
            created_at=now,
            created_by=uow.actor.user_id,
        )
    )
    challan.updated_at = now
    uow.flush()
    uow.audit(
        "challans.conversion.record",
        resource_type=RESOURCE,
        resource_id=challan.id,
        resource_label=challan.challan_number,
        details={
            "conversion_id": str(conversion_id),
            "line_count": len(snapshot),
            "posted": posting_id is not None,
        },
    )
    from app.modules.challans.transitions import close_when_settled

    close_when_settled(uow, challan, f"All material converted or returned (receipt {data.reference})")
    uow.flush()
    return challan


def _post(
    uow: UnitOfWork,
    challan: Challan,
    conversion_id: uuid.UUID,
    lines: dict[uuid.UUID, ChallanLine],
    wanted: dict[uuid.UUID, Decimal],
    reference: str,
) -> uuid.UUID | None:
    """The consume posting (holding at the vendor -> production) for the lines whose issue moved stock."""
    if challan.issue_posting_id is None:
        return None  # issued before go-live: documents only
    from app.modules.inventory import service as inventory
    from app.modules.inventory.enums import LocationType

    moved = inventory.movements_by_source_line(uow, challan.issue_posting_id, list(wanted))
    production = inventory.company_location(uow, LocationType.PRODUCTION).id
    posting_lines = []
    for line_id, qty in wanted.items():
        movements = moved.get(line_id) or []
        if not movements or lines[line_id].product_id is None:
            continue  # a non-stock line: the figure only
        first = movements[0]
        posting_lines.append(
            inventory.PostingLine(
                product_id=lines[line_id].product_id,  # type: ignore[arg-type]
                quantity=qty,
                uom_code=lines[line_id].uom_code,
                from_location_id=first.to_location_id,
                to_location_id=production,
                lot_id=first.lot_id,
                owner_party_id=first.owner_party_id,
                counterparty_party_id=challan.party_id,
                source_line_type="challans.challan_line",
                source_line_id=line_id,
            )
        )
    if not posting_lines:
        return None
    receipt = inventory.post_movement(
        uow,
        inventory.PostingRequest(
            source_type="challan",
            source_id=conversion_id,
            purpose="consume",
            lines=tuple(posting_lines),
            source_label=f"{challan.challan_number} converted",
            reason=f"Converted by the vendor; receipt {reference}"[:500],
        ),
    )
    return receipt.posting.id


def record_conversion_command(
    uow: UnitOfWork, challan_id: uuid.UUID, data: ChallanConversionCreate
) -> tuple[ChallanDetail, bool]:
    """HTTP entry point (``Idempotency-Key`` required: the command posts stock)."""
    if not uow.actor.idempotency_key:
        raise ValidationFailed(
            "Recording a conversion requires an Idempotency-Key header",
            code="idempotency_key_required",
            errors=[
                {
                    "loc": ["header", "Idempotency-Key"],
                    "msg": "required for this command",
                    "code": "idempotency_key_required",
                }
            ],
        )
    return idempotent(
        uow,
        f"challans.conversion:{challan_id}",
        data,
        lambda: service.detail(uow, record_conversion(uow, challan_id, data)),
        ChallanDetail,
    )
