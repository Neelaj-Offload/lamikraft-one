"""The expenses test world: the Slice-1 personas (Meera and Neha sales, own scope; Sahil management; Ananya finance;
Priya admin; Ravi operations; Kabir warehouse) and helpers to file and move claims through the service."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select

from app.modules.expenses import service
from app.modules.expenses.models import ExpenseClaim
from app.modules.expenses.schemas import ClaimCreate, ClaimRead, ClaimTransition
from app.platform.authz.context import ActorContext
from app.platform.events.models import DomainEvent
from app.platform.uow import UnitOfWork
from app.seed.context import D0
from app.seed.world import keys
from tests.integration.catalogue.world import World

ANANYA, SAHIL, PRIYA, MEERA, NEHA, RAVI, KABIR = (
    keys.USERS.ANANYA, keys.USERS.SAHIL, keys.USERS.PRIYA, keys.USERS.MEERA, keys.USERS.NEHA, keys.USERS.RAVI,
    keys.USERS.KABIR,
)
YESTERDAY = (D0 - timedelta(days=1)).date()


class ExpWorld(World):
    @contextmanager
    def uow(self, person: str) -> Iterator[UnitOfWork]:
        actor = self.actor(person).with_(idempotency_key=str(uuid.uuid7()))
        with UnitOfWork(actor, clock=self.ctx.clock) as uow:
            yield uow

    def system(self) -> UnitOfWork:
        return UnitOfWork(ActorContext.system(self.company_id, reason="test"), clock=self.ctx.clock)

    def claim(self, person: str = MEERA, *, amount: str = "640.00", category: str = "travel", submit: bool = False,
              **extra: Any) -> ClaimRead:
        body: dict[str, Any] = {"expense_date": YESTERDAY, "category": category, "amount": Decimal(amount),
                                "description": "Taxi to the Nordhaus showroom", "submit": submit, **extra}
        with self.uow(person) as uow:
            return service.read(uow, service.create_claim(uow, ClaimCreate(**body)))

    def get(self, claim_id: uuid.UUID, person: str = MEERA) -> ClaimRead:
        with self.uow(person) as uow:
            return service.get_claim(uow, claim_id)

    def act(self, person: str, claim_id: uuid.UUID, action: str, *, version: int | None = None, **extra: Any) -> ClaimRead:
        with self.uow(person) as uow:
            if version is None:
                row = uow.session.get(ExpenseClaim, claim_id)
                version = row.version if row is not None else 1
            claim = service.transition(uow, claim_id, ClaimTransition(action=action, expected_version=version, **extra))  # type: ignore[arg-type]
            return service.read(uow, claim)

    def events(self, name: str) -> list[DomainEvent]:
        with self.system() as uow:
            return list(uow.session.scalars(select(DomainEvent).where(
                DomainEvent.company_id == self.company_id, DomainEvent.event_type == name).order_by(DomainEvent.seq)))


@pytest.fixture
def exp_world(personas: World) -> ExpWorld:
    return ExpWorld(personas.company_id, personas.branch_id, personas.ctx, personas.actors)
