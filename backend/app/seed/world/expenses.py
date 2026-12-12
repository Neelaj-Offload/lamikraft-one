"""Fixture reimbursement claims (docs/architecture/fixtures.md §8.1, December 2026), created through the expenses
service in INR:

- ``EXP_MEERA_TAXI``: Meera's taxi fare (travel, INR 640.00, spent D-2), submitted D-1 10:00 and waiting for an
  approver (Sahil, or Priya as admin): the Inbox shows "Approve CLM-… from Meera Iyer";
- ``EXP_RAVI_COURIER``: Ravi's courier charge (courier, INR 1,250.00, spent D-6), submitted D-6, approved by Sahil D-5
  and paid by Ananya D-4 (it shows in the profit and loss under paid reimbursements).

Re-running is idempotent (each claim is found again by its claimant and description).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.modules.expenses import service
from app.modules.expenses.models import ExpenseClaim
from app.modules.expenses.schemas import ClaimCreate, ClaimTransition
from app.platform.authz.actors import actor_for_member
from app.platform.uow import UnitOfWork
from app.seed.context import D0, SeedContext
from app.seed.world import keys
from app.seed.world.parties import at_ist


def _uow(ctx: SeedContext, person: str) -> UnitOfWork:
    return UnitOfWork(actor_for_member(ctx.company_id, ctx.ref(person), channel="cli"), clock=ctx.clock)


def _day(offset: int) -> date:
    return (D0 + timedelta(days=offset)).date()


def _existing(ctx: SeedContext, person: str, description: str) -> ExpenseClaim | None:
    with _uow(ctx, person) as uow:
        return uow.session.scalars(select(ExpenseClaim).where(
            ExpenseClaim.company_id == ctx.company_id, ExpenseClaim.owner_user_id == ctx.ref(person),
            ExpenseClaim.description == description)).first()


def _act(ctx: SeedContext, person: str, claim_id: object, action: str) -> None:
    with _uow(ctx, person) as uow:
        claim = uow.session.get(ExpenseClaim, claim_id)
        assert claim is not None
        service.transition(uow, claim.id, ClaimTransition(action=action, expected_version=claim.version))  # type: ignore[arg-type]


def seed_expenses(ctx: SeedContext) -> None:
    refs, texts, amounts = keys.EXPENSE_CLAIMS, keys.EXPENSE_TEXTS, keys.EXPENSE_AMOUNTS
    before = ctx.clock.now()
    found = _existing(ctx, keys.USERS.MEERA, texts.MEERA_TAXI)
    if found is None:
        ctx.at(at_ist(-1, 10, 0))
        with _uow(ctx, keys.USERS.MEERA) as uow:
            found = service.create_claim(uow, ClaimCreate(
                expense_date=_day(-2), category="travel", amount=Decimal(amounts.MEERA_TAXI), currency="INR",
                description=texts.MEERA_TAXI, submit=True))
    ctx.refs[refs.MEERA_TAXI] = found.id

    found = _existing(ctx, keys.USERS.RAVI, texts.RAVI_COURIER)
    if found is None:
        ctx.at(at_ist(-6, 16, 0))
        with _uow(ctx, keys.USERS.RAVI) as uow:
            found = service.create_claim(uow, ClaimCreate(
                expense_date=_day(-6), category="courier", amount=Decimal(amounts.RAVI_COURIER), currency="INR",
                description=texts.RAVI_COURIER, submit=True))
        ctx.at(at_ist(-5, 11, 0))
        _act(ctx, keys.USERS.SAHIL, found.id, "approve")
        ctx.at(at_ist(-4, 15, 0))
        _act(ctx, keys.USERS.ANANYA, found.id, "pay")
    ctx.refs[refs.RAVI_COURIER] = found.id
    ctx.at(before)
