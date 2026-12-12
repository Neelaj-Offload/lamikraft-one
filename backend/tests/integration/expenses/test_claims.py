"""Reimbursement claims through the service: own-scope reading, the draft → submitted → approved → paid lifecycle,
rejection with a reason, who may approve (management, never the claimant) and pay (management, finance), 409 for a
transition from the wrong status or a stale version, validation, audit, events with ids only, the Inbox tasks of the
``fin.expense_claims`` family and tenant isolation (RLS)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from app.core.errors import Forbidden, InvalidTransition, NotFound, ValidationFailed, VersionConflict
from app.modules.expenses import service
from app.modules.expenses.schemas import ClaimUpdate
from app.modules.tasks.models import Issue, Task, TaskCandidate
from app.platform.audit.models import AuditLog
from app.seed.context import D0
from app.seed.world import keys
from tests.integration.catalogue.world import build_personas
from tests.integration.expenses.world import ANANYA, KABIR, MEERA, NEHA, PRIYA, RAVI, SAHIL, ExpWorld
from tests.support import drain

pytestmark = pytest.mark.db


def _issue(w: ExpWorld, claim_id: object) -> Issue:
    with w.system() as uow:
        return uow.session.scalars(select(Issue).where(
            Issue.company_id == w.company_id, Issue.family == "fin.expense_claims", Issue.root_ref_id == claim_id)).one()


def _open_tasks(w: ExpWorld, issue: Issue) -> list[Task]:
    with w.system() as uow:
        return list(uow.session.scalars(select(Task).where(Task.issue_id == issue.id, Task.state.in_(["open", "in_progress"]))))


def _candidates(w: ExpWorld, task: Task) -> set:
    with w.system() as uow:
        return set(uow.session.scalars(select(TaskCandidate.user_id).where(TaskCandidate.task_id == task.id)))


def test_claimant_files_and_reads_only_their_own(exp_world: ExpWorld) -> None:
    w = exp_world
    c = w.claim(MEERA)
    assert c.status == "draft" and c.claim_number.startswith(f"CLM-{D0.year}-")
    assert c.amount.currency == "INR" and c.amount.amount == Decimal("640.00")  # the company's base currency
    assert c.claimant.id == w.user_id(MEERA) and c.category_label == "Travel"
    assert c.capabilities["update"].allowed and not c.capabilities["approve"].allowed
    assert [t.action for t in c.allowed_transitions] == ["submit"]
    # a peer (own scope) neither sees it nor finds it in a list
    with pytest.raises(NotFound):
        w.get(c.id, NEHA)
    with w.uow(NEHA) as uow:
        assert service.list_claims(uow).total == 0
    with pytest.raises(NotFound):
        w.act(NEHA, c.id, "submit")
    # management and finance read every claim; Meera's own list holds hers
    assert w.get(c.id, SAHIL).id == c.id and w.get(c.id, ANANYA).id == c.id
    with w.uow(MEERA) as uow:
        assert [x.id for x in service.list_claims(uow, mine=True).items] == [c.id]
    with w.uow(SAHIL) as uow:
        assert service.list_claims(uow, mine=True).total == 0
        assert [x.id for x in service.list_claims(uow, status=["draft"]).items] == [c.id]


def test_full_lifecycle_with_audit_events_and_inbox_tasks(exp_world: ExpWorld) -> None:
    w = exp_world
    c = w.claim(MEERA, submit=True)
    assert c.status == "submitted" and c.submitted_at is not None
    drain()
    issue = _issue(w, c.id)
    [task] = _open_tasks(w, issue)
    approvers = _candidates(w, task)
    assert task.kind == "approve_expense_claim" and {w.user_id(SAHIL), w.user_id(PRIYA)} <= approvers
    assert task.title == f"Approve {c.claim_number} from {keys.PEOPLE[MEERA].name} (INR 640.00)"
    assert w.user_id(MEERA) not in approvers and w.user_id(ANANYA) not in approvers
    # the claimant and finance may not approve; management may
    with pytest.raises(Forbidden):
        w.act(MEERA, c.id, "approve")
    with pytest.raises(Forbidden):
        w.act(ANANYA, c.id, "approve")
    seen = w.get(c.id, SAHIL)
    assert seen.capabilities["approve"].allowed and {t.action for t in seen.allowed_transitions} == {"approve", "reject"}
    c = w.act(SAHIL, c.id, "approve")
    assert c.status == "approved" and c.approved_by and c.approved_by.id == w.user_id(SAHIL)
    drain()
    [task] = _open_tasks(w, _issue(w, c.id))
    payers = _candidates(w, task)
    assert task.kind == "pay_expense_claim" and {w.user_id(ANANYA), w.user_id(SAHIL)} <= payers
    assert w.user_id(MEERA) not in payers
    # the claimant cannot pay; finance can, with a reference
    with pytest.raises(Forbidden):
        w.act(MEERA, c.id, "pay")
    c = w.act(ANANYA, c.id, "pay", payment_reference="UPI 4471")
    assert c.status == "paid" and c.paid_on == D0.date() and c.payment_reference == "UPI 4471"
    assert c.allowed_transitions == []
    drain()
    issue = _issue(w, c.id)
    assert issue.state != "open" and _open_tasks(w, issue) == []
    # events carry ids, the number, the claimant, the category and the version: never the amount or text
    for name in ("expenses.claim.submitted", "expenses.claim.approved", "expenses.claim.paid"):
        [event] = w.events(name)
        assert set(event.payload) == {"claim_id", "claim_number", "owner_user_id", "category", "version", "origin"}
    with w.system() as uow:
        actions = list(uow.session.scalars(select(AuditLog.action).where(
            AuditLog.company_id == w.company_id, AuditLog.resource_id == c.id).order_by(AuditLog.occurred_at, AuditLog.id)))
    assert actions == ["expenses.claim.created", "expenses.claim.submitted", "expenses.claim.approved",
                       "expenses.claim.paid"]


def test_rejection_needs_a_reason_and_is_final(exp_world: ExpWorld) -> None:
    w = exp_world
    c = w.claim(RAVI, category="courier", amount="1250", submit=True)
    drain()
    assert _open_tasks(w, _issue(w, c.id))
    with pytest.raises(ValidationFailed):
        w.act(SAHIL, c.id, "reject")
    with pytest.raises(ValidationFailed):
        w.act(SAHIL, c.id, "reject", reason="   ")
    c = w.act(SAHIL, c.id, "reject", reason="Courier was billed to the customer")
    assert c.status == "rejected" and c.rejection_reason == "Courier was billed to the customer"
    assert c.rejected_by and c.rejected_by.id == w.user_id(SAHIL)
    with pytest.raises(InvalidTransition):
        w.act(SAHIL, c.id, "approve")
    with pytest.raises(InvalidTransition):
        w.act(RAVI, c.id, "submit")
    drain()
    issue = _issue(w, c.id)
    assert issue.state != "open" and _open_tasks(w, issue) == []


def test_claimant_never_approves_their_own_claim(exp_world: ExpWorld) -> None:
    w = exp_world
    c = w.claim(SAHIL, submit=True)
    assert not w.get(c.id, SAHIL).capabilities["approve"].allowed
    with pytest.raises(Forbidden) as err:
        w.act(SAHIL, c.id, "approve")
    assert err.value.code == "claimant_cannot_approve"
    drain()
    [task] = _open_tasks(w, _issue(w, c.id))
    assert w.user_id(SAHIL) not in _candidates(w, task) and w.user_id(PRIYA) in _candidates(w, task)
    assert w.act(PRIYA, c.id, "approve").status == "approved"


def test_invalid_transitions_and_stale_versions_are_conflicts(exp_world: ExpWorld) -> None:
    w = exp_world
    c = w.claim(MEERA)
    with pytest.raises(InvalidTransition) as err:
        w.act(SAHIL, c.id, "approve")  # still a draft
    assert err.value.status == 409 and err.value.extra["allowed_transitions"] == ["submit"]
    with pytest.raises(InvalidTransition):
        w.act(ANANYA, c.id, "pay")
    with pytest.raises(VersionConflict):
        w.act(MEERA, c.id, "submit", version=c.version + 5)
    c = w.act(MEERA, c.id, "submit")
    with pytest.raises(InvalidTransition):
        w.act(MEERA, c.id, "submit")
    with pytest.raises(InvalidTransition):
        w.act(ANANYA, c.id, "pay")  # not yet approved
    # a submitted claim is no longer editable
    with w.uow(MEERA) as uow, pytest.raises(InvalidTransition):
        service.update_claim(uow, c.id, ClaimUpdate(expected_version=c.version, amount=Decimal("700")))


def test_drafts_are_edited_by_their_claimant_and_input_is_validated(exp_world: ExpWorld) -> None:
    w = exp_world
    c = w.claim(MEERA)
    with w.uow(MEERA) as uow:
        updated = service.read(uow, service.update_claim(uow, c.id, ClaimUpdate(
            expected_version=c.version, amount=Decimal("712.50"), category="food", description="Lunch with Maison")))
    assert updated.amount.amount == Decimal("712.50") and updated.category == "food" and updated.version > c.version
    with w.uow(SAHIL) as uow, pytest.raises(Forbidden):
        service.update_claim(uow, c.id, ClaimUpdate(expected_version=updated.version, amount=Decimal("1")))
    tomorrow = (D0 + timedelta(days=1)).date()
    for bad in ({"category": "jewellery"}, {"amount": "10.005"}, {"amount": "0"}, {"expense_date": tomorrow}):
        with pytest.raises(ValidationFailed):
            w.claim(MEERA, **bad)  # type: ignore[arg-type]
    # every role template files claims (the warehouse assistant included) in any enabled currency
    eur = w.claim(KABIR, amount="12.40", currency="EUR")
    assert eur.amount.currency == "EUR"
    with w.uow(KABIR) as uow:
        options = service.options(uow)
    assert options.default_currency == "INR" and options.currencies[0] == "INR"
    assert [c.code for c in options.categories] == ["travel", "food", "courier", "exhibition", "other"]


def test_claims_are_isolated_between_companies(exp_world: ExpWorld) -> None:
    w = exp_world
    c = w.claim(MEERA, submit=True)
    other = build_personas()
    from app.platform.uow import UnitOfWork

    with UnitOfWork(other.actor(SAHIL), clock=other.ctx.clock) as uow:
        with pytest.raises(NotFound):
            service.get_claim(uow, c.id)
        assert service.list_claims(uow).total == 0
        # row-level security: even an unfiltered count sees only the other company's rows
        assert uow.session.execute(text("SELECT count(*) FROM expenses_claim")).scalar_one() == 0
    with w.system() as uow:
        assert uow.session.execute(text("SELECT count(*) FROM expenses_claim")).scalar_one() == 1
