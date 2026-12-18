"""Challans issued from a billing entity (meeting of 2026-12-08: Crown and Panel Art each issue their own challans).

A new challan is issued as the company's default entity unless it names another; the printed FROM block shows that
entity's legal name, address and GSTIN; a duplicate keeps the entity; an unknown code is refused; a company without
entities keeps printing its own identity.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from app.core.errors import ValidationFailed
from app.modules.challans import documents
from app.modules.challans import service as challans
from app.modules.challans.models import Challan, ChallanLine
from app.modules.challans.schemas import (
    ChallanCreate,
    ChallanFilters,
    ChallanLineCreate,
    ChallanUpdate,
    LineType,
)
from app.seed.world import keys
from app.seed.world.procurement import seed_billing_entities
from tests.integration.inventory.world import InvWorld

pytestmark = pytest.mark.db
RAVI = keys.USERS.RAVI
CROWN, PANELART = keys.BILLING_ENTITIES.CROWN, keys.BILLING_ENTITIES.PANELART


def _create(w: InvWorld, **header: object) -> uuid.UUID:
    with w.uow(RAVI) as uow:
        return challans.create_challan(uow, ChallanCreate.model_validate({
            "party_id": str(w.ref("MAISON")),
            "lines": [ChallanLineCreate(line_type=LineType.MANUAL, item_name="Sample board", quantity=Decimal(2))],
            **header,
        })).id


def _company(w: InvWorld, challan_id: uuid.UUID) -> dict[str, object]:
    with w.uow(RAVI) as uow:
        c = uow.repo(Challan).get(challan_id)
        lines = list(uow.session.query(ChallanLine).filter(ChallanLine.challan_id == challan_id))
        return documents.build_snapshot(uow, c, lines, revision_no=0, issued_at=None)["company"]


def test_a_challan_is_issued_as_a_billing_entity_and_prints_it(inv_world: InvWorld) -> None:
    w = inv_world
    plain = _create(w)  # no entities yet: the company identity is printed
    assert challans.get_challan(w.actor(RAVI), plain).billing_entity is None
    assert "Panel Art" not in str(_company(w, plain)["legal_name"])

    seed_billing_entities(w.ctx)
    default = _create(w)
    read = challans.get_challan(w.actor(RAVI), default)
    assert read.billing_entity is not None and read.billing_entity.code == CROWN  # the default entity
    crown = keys.BILLING_ENTITY_DETAILS[CROWN]
    company = _company(w, default)
    assert company["legal_name"] == crown["legal_name"] and company["display_name"] == "Crown"
    assert company["lines"][: len(crown["address_lines"])] == crown["address_lines"]  # type: ignore[index]
    assert f"GSTIN {crown['gstin']}" in company["lines"]  # type: ignore[operator]

    panel = _create(w, billing_entity_code=PANELART)
    assert _company(w, panel)["legal_name"] == keys.BILLING_ENTITY_DETAILS[PANELART]["legal_name"]
    listed = {r.id: r.billing_entity for r in challans.list_challans(w.actor(RAVI), ChallanFilters(), limit=200).items}
    assert listed[plain] is None
    assert (listed[default].code, listed[panel].code, listed[panel].name) == (CROWN, PANELART, "Panel Art")  # type: ignore[union-attr]

    # "Sent from" left empty is the issuing entity, not the company's generic default
    assert challans.get_challan(w.actor(RAVI), default).source_location == "Crown"
    assert challans.get_challan(w.actor(RAVI), panel).source_location == "Panel Art"
    typed = _create(w, source_location="Kolkata warehouse")

    with w.uow(RAVI) as uow:  # a draft can change hands between entities; the automatic "Sent from" follows
        version = uow.repo(Challan).get(default).version
        challans.update_challan(uow, default, ChallanUpdate(expected_version=version, billing_entity_code=PANELART))
        version = uow.repo(Challan).get(typed).version
        challans.update_challan(uow, typed, ChallanUpdate(expected_version=version, billing_entity_code=PANELART))
    moved = challans.get_challan(w.actor(RAVI), default)
    assert (moved.billing_entity.code, moved.source_location) == (PANELART, "Panel Art")  # type: ignore[union-attr]
    assert challans.get_challan(w.actor(RAVI), typed).source_location == "Kolkata warehouse"  # a typed one stays

    with pytest.raises(ValidationFailed) as excinfo:
        _create(w, billing_entity_code="NOPE")
    assert {(e["loc"][-1], e["code"]) for e in excinfo.value.extra["errors"]} == {("billing_entity_code", "unknown_billing_entity")}
