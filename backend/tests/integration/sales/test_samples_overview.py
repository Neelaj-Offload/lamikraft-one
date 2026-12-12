"""Samples "in making" and the samples overview (December scope L1) on real PostgreSQL.

``requested -> in_making -> dispatched`` (``requested -> dispatched`` stays valid), cancel while being made, the
``sales.sample.making_started`` event, and ``GET /sales/samples/overview``: open orders, in making, made and sent,
SAMPLE stock and the customers who received samples, each inside the caller's sample scope.

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L1)
"""

from __future__ import annotations

import uuid
from types import MappingProxyType

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.errors import InvalidTransition
from app.modules.parties import service as parties
from app.modules.parties.schemas import PartyCreate
from app.modules.sales import service as sales
from app.modules.sales.schemas import SampleCreate, SampleTransition, SampleUpdate
from app.platform.events.models import DomainEvent
from app.seed.world import keys
from tests.integration.sales.http import as_
from tests.integration.sales.world import SalesWorld

pytestmark = pytest.mark.db

MEERA, NEHA, SAHIL = keys.USERS.MEERA, keys.USERS.NEHA, keys.USERS.SAHIL


def _customer(world: SalesWorld, name: str, user: str = MEERA) -> uuid.UUID:
    with world.uow(user) as uow:
        return parties.create_party(uow, PartyCreate.model_validate(
            {"legal_name": name, "country_code": "DE", "default_currency": "EUR", "roles": ["customer"], "status": "prospect"}
        )).id


def _sample(world: SalesWorld, party_id: uuid.UUID, user: str = MEERA, **extra: object):  # type: ignore[no-untyped-def]
    with world.uow(user, idempotency_key=str(uuid.uuid7())) as uow:
        return sales.create_sample(uow, SampleCreate.model_validate(
            {"party_id": str(party_id), "description": "Walnut serving board", "quantity": "2", **extra}))


def _step(world: SalesWorld, sample_id: uuid.UUID, action: str, user: str = MEERA, **extra: object):  # type: ignore[no-untyped-def]
    with world.uow(user, idempotency_key=str(uuid.uuid7())) as uow:
        version = sales.get_sample(uow, sample_id).version
        return sales.sample_read(uow, sales.transition_sample(uow, sample_id, SampleTransition.model_validate(
            {"action": action, "expected_version": version, **extra})))


def test_making_sits_between_requested_and_dispatched(world: SalesWorld) -> None:
    party = _customer(world, "Making Kitchens GmbH")
    sample = _sample(world, party)
    with world.uow(MEERA) as uow:
        read = sales.get_sample(uow, sample.id)
    assert [t.action for t in read.allowed_transitions] == ["dispatch", "start_making", "cancel"]

    making = _step(world, sample.id, "start_making")
    assert making.status == "in_making" and making.making_started_at is not None
    assert [t.action for t in making.allowed_transitions] == ["dispatch", "cancel"]
    with world.uow(MEERA) as uow:  # the quantity can still change while it is being made
        changed = sales.update_sample(uow, sample.id, SampleUpdate(expected_version=making.version, quantity="3"))
        assert changed.quantity == 3
        event = uow.session.scalars(select(DomainEvent).where(
            DomainEvent.event_type == "sales.sample.making_started", DomainEvent.aggregate_id == sample.id)).one()
        assert event.payload["sample_id"] == str(sample.id)
    with pytest.raises(InvalidTransition):  # once only
        _step(world, sample.id, "start_making")

    sent = _step(world, sample.id, "dispatch", dispatch_reference="DTDC 8812")
    assert sent.status == "dispatched" and sent.dispatched_at is not None
    with pytest.raises(InvalidTransition):
        _step(world, sample.id, "start_making")
    with world.uow(MEERA) as uow:
        lineage = sales.sample_lineage(uow, sample.id)
    kinds = [e.kind for e in lineage.timeline]
    assert kinds.index("sample_requested") < kinds.index("sample_making_started") < kinds.index("sample_dispatched")


def test_requested_can_still_be_dispatched_or_cancelled_directly(world: SalesWorld) -> None:
    party = _customer(world, "Direct Dispatch Haus")
    direct = _step(world, _sample(world, party).id, "dispatch", dispatch_reference="Hand delivered")
    assert direct.status == "dispatched" and direct.making_started_at is None
    making = _step(world, _sample(world, party).id, "start_making")
    cancelled = _step(world, making.id, "cancel", reason="Customer changed the decor")
    assert cancelled.status == "cancelled"


def test_overview_blocks_customers_and_scope(world: SalesWorld) -> None:
    alpha, beta = _customer(world, "Overview Alpha GmbH"), _customer(world, "Overview Beta GmbH")
    gamma = _customer(world, "Overview Gamma GmbH", user=NEHA)
    with world.uow(MEERA) as uow:
        before = sales.sample_overview(uow)
    open_a = _sample(world, alpha)
    making_a = _step(world, _sample(world, alpha).id, "start_making")
    _step(world, _sample(world, alpha).id, "dispatch", dispatch_reference="DHL 1")
    delivered = _step(world, _sample(world, alpha).id, "dispatch", dispatch_reference="DHL 2")
    _step(world, delivered.id, "deliver", evidence_kind="courier_tracking")
    _step(world, _sample(world, beta).id, "dispatch", dispatch_reference="DHL 3")
    _sample(world, gamma, user=NEHA, sent_on="2026-09-01")  # Neha's: outside Meera's scope

    with world.uow(MEERA) as uow:
        overview = sales.sample_overview(uow)
    assert overview.open_orders.count == before.open_orders.count + 1
    assert overview.in_making.count == before.in_making.count + 1
    assert overview.sent.count == before.sent.count + 3
    assert open_a.id in {r.id for r in overview.open_orders.items}
    making_row = next(r for r in overview.in_making.items if r.id == making_a.id)
    assert making_row.status == "in_making" and making_row.since == making_a.making_started_at
    assert making_row.path == f"/sales/samples/{making_a.id}"
    counts = {c.party.display_name: c.samples for c in overview.customers}
    assert counts["Overview Alpha GmbH"] == 2 and counts["Overview Beta GmbH"] == 1
    assert "Overview Gamma GmbH" not in counts
    names = [c.party.display_name for c in overview.customers]
    assert names.index("Overview Alpha GmbH") < names.index("Overview Beta GmbH")  # most samples first
    assert overview.customer_count >= 2 and overview.stock is not None  # sales may read stock

    with world.uow(SAHIL) as uow:  # management reads every sample
        company = sales.sample_overview(uow)
    assert "Overview Gamma GmbH" in {c.party.display_name for c in company.customers}
    assert company.sent.count >= overview.sent.count + 1

    no_stock = world.actor(MEERA)
    perms = {k: v for k, v in no_stock.permissions.items() if k != "inventory.stock.read"}
    with world.uow(MEERA, permissions=MappingProxyType(perms)) as uow:
        assert sales.sample_overview(uow).stock is None


def test_overview_route(sales_client: TestClient) -> None:
    res = sales_client.get("/api/v1/sales/samples/overview", headers=as_(MEERA))
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {"open_orders", "in_making", "sent", "stock", "customers", "customer_count"}
    assert set(body["open_orders"]) == {"count", "items"}
    forbidden = sales_client.get("/api/v1/sales/samples/overview", headers=as_(keys.USERS.ANANYA))
    assert forbidden.status_code == 403
