"""``fin.expense_claims`` (events.md §4, December 2026): one issue per claim waiting on someone.

- a **submitted** claim: an "Approve …" task offered to the members who may approve it (``expenses.claim.approve``),
  never its claimant;
- an **approved** claim: a "Pay …" task offered to the members who may pay it (``expenses.claim.execute``);
- rejected or paid: the issue closes (rejected as cancelled).

Triggered by ``expenses.claim.{submitted,approved,rejected,paid}`` through the ``tasks.rules`` consumer; the claim is
re-read through the source reader, so replays change nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

from app.modules.expenses.policies import APPROVE, PAY, READ
from app.modules.tasks import completion, responsibility
from app.modules.tasks.models import DueKind, IssueResolution, MemberRole, Sensitivity, TaskState
from app.modules.tasks.rules.outcome import Closure, IssueOutcome, MemberSpec, TaskSpec
from app.modules.tasks.visibility import SourceCache
from app.platform.events.models import DomainEvent
from app.platform.uow import UnitOfWork

FAMILY = "fin.expense_claims"
CLAIM = "expenses.claim"
EVENTS = ("expenses.claim.submitted", "expenses.claim.approved", "expenses.claim.rejected", "expenses.claim.paid")


def _uuid(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def holders(uow: UnitOfWork, key: str, *, exclude: uuid.UUID | None = None) -> tuple[uuid.UUID, ...]:
    """Active members holding ``key`` (evaluated as each member), minus ``exclude``."""
    out = []
    for user_id in responsibility.active_member_ids(uow):
        if user_id == exclude:
            continue
        actor = responsibility.member_actor(uow, user_id)
        if actor is not None and actor.can(key):
            out.append(user_id)
    return tuple(out)


def on_claim_event(uow: UnitOfWork, event: DomainEvent, cache: SourceCache) -> Iterator[IssueOutcome | None]:
    claim_id = _uuid((event.payload or {}).get("claim_id")) or event.aggregate_id
    if claim_id is not None:
        yield derive_claim(uow, claim_id, cache=cache)


def _task(uow: UnitOfWork, c: Any, *, kind: str, title: str, check: str, permission: str,
          candidates: tuple[uuid.UUID, ...]) -> TaskSpec:
    queue = None if candidates else responsibility.resolve(uow, FAMILY, []).queue_code
    return TaskSpec(
        dedup_key=f"claim:{c.source_id}:{kind}", kind=kind, title=title, completion_check=check,
        required_permission=permission, facts=dict(c.facts), primary_ref_type=CLAIM, primary_ref_id=c.source_id,
        primary_ref_version=c.version, queue_code=queue, due_kind=DueKind.SOFT.value, due_at=uow.now(),
        scope_owner_id=c.owner_user_id, candidates=candidates, sensitivity=Sensitivity.FINANCE.value,
    )


def derive_claim(uow: UnitOfWork, claim_id: uuid.UUID, *, cache: SourceCache) -> IssueOutcome | None:
    c = cache.read(uow, CLAIM, claim_id)
    if c is None:
        return None
    number, name = c.facts["claim_number"], c.facts["claimant_name"]
    money = c.money[0] if c.money else None
    amount = f" ({money.currency} {money.amount})" if money else ""
    tasks: list[TaskSpec] = []
    if c.status == "submitted":
        tasks.append(_task(uow, c, kind="approve_expense_claim", check="expense_claim_decided", permission=APPROVE,
                           title=f"Approve {number} from {name}{amount}",
                           candidates=holders(uow, APPROVE, exclude=c.owner_user_id)))
    elif c.status == "approved":
        tasks.append(_task(uow, c, kind="pay_expense_claim", check="expense_claim_paid", permission=PAY,
                           title=f"Pay {number} to {name}{amount}", candidates=holders(uow, PAY)))
    return IssueOutcome(
        issue_key=f"claim:{claim_id}", family=FAMILY, root_ref_type=CLAIM, root_ref_id=claim_id,
        title=f"Reimbursement {number} · {name}", title_facts={"label": c.label}, required_permission=READ,
        scope_owner_id=c.owner_user_id, sensitivity=Sensitivity.FINANCE.value,
        members=[MemberSpec(
            key=f"{CLAIM}:{claim_id}", ref_type=CLAIM, ref_id=claim_id, ref_version=c.version, label=c.label,
            facts=dict(c.facts), required_permission=READ, role=MemberRole.ROOT.value, scope_owner_id=c.owner_user_id,
        )],
        tasks=tasks,
        closure=Closure(TaskState.CANCELLED.value if c.status == "rejected" else TaskState.DONE.value,
                        {"reason": f"claim_{c.status}"}),
        resolution=IssueResolution.COMPLETED.value, root_version=c.version,
    )


# ---- completion checks ----------------------------------------------------------------------------------------------
def _read(uow: UnitOfWork, ref_id: Any) -> Any:
    from app.platform import sources

    return sources.read(uow, CLAIM, ref_id) if ref_id else None


def _decided(uow: UnitOfWork, task: Any) -> completion.CompletionResult:
    c = _read(uow, task.primary_ref_id)
    if c is None or c.status != "submitted":
        return completion.CompletionResult(True, evidence={"claim": c.status if c else "gone"})
    return completion.CompletionResult(False, remaining=["approve_or_reject"])


def _paid(uow: UnitOfWork, task: Any) -> completion.CompletionResult:
    c = _read(uow, task.primary_ref_id)
    if c is None or c.status != "approved":
        return completion.CompletionResult(True, evidence={"claim": c.status if c else "gone"})
    return completion.CompletionResult(False, remaining=["mark_paid"])


CHECKS = {"expense_claim_decided": _decided, "expense_claim_paid": _paid}


def register_checks() -> None:
    for code, fn in CHECKS.items():
        completion.register(code)(fn)
        completion.CHECK_SOURCES.setdefault(code, CLAIM)
