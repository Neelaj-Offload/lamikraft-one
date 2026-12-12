"""Expense claims: create (with a receipt photo), edit a draft, submit, approve or reject with a reason, mark paid.

State machine (enums.TRANSITIONS): ``draft → submitted → approved → paid``, or ``submitted → rejected``. A transition
from the wrong status is 409 ``invalid_transition``; a claim outside the actor's read scope is 404; a visible claim the
actor may not act on is 403 (the claimant never approves or rejects their own claim). Every change is audited and each
transition emits ``expenses.claim.<verb>`` (ids only), which the ``fin.expense_claims`` rule family turns into Inbox
tasks for the people who may approve or pay.

``paid_totals`` is the public reader the finance P&L uses (paid claims by month and category).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from app.core.clock import local_date
from app.core.errors import InvalidTransition, NotFound, ValidationFailed
from app.core.http.capabilities import Capability, TransitionRead
from app.core.http.pagination import Page
from app.core.money import CURRENCY_EXPONENT, Money, quantize_money
from app.modules.expenses import events as ev
from app.modules.expenses.enums import ACTION_PERMISSION, TRANSITIONS, ClaimAction, ClaimStatus
from app.modules.expenses.models import ExpenseClaim
from app.modules.expenses.policies import APPROVE, CREATE, PAY, READ, UPDATE
from app.modules.expenses.schemas import (
    CategoryTotal,
    ClaimCreate,
    ClaimOptions,
    ClaimRead,
    ClaimReceipt,
    ClaimTransition,
    ClaimUpdate,
    ExpenseUserRef,
    PaidClaimTotals,
)
from app.platform.uow import UnitOfWork

__all__ = ["APPROVE", "CREATE", "PAY", "READ", "UPDATE"]

RECEIPT_KINDS = frozenset({"png", "jpeg", "webp", "gif", "pdf"})
CAPABILITY_ACTIONS = ("update", "approve", "execute")
TRANSITION_EVENTS = {
    ClaimAction.SUBMIT.value: ev.SUBMITTED,
    ClaimAction.APPROVE.value: ev.APPROVED,
    ClaimAction.REJECT.value: ev.REJECTED,
    ClaimAction.PAY.value: ev.PAID,
}


# ---- helpers ---------------------------------------------------------------------------------------------------------
def _company(uow: UnitOfWork) -> Any:
    from app.platform.org.models import Company

    return uow.session.get(Company, uow.actor.company_id)


def today(uow: UnitOfWork) -> date:
    company = _company(uow)
    return local_date(uow.now(), (company.default_time_zone if company else None) or "Asia/Kolkata")


def base_currency(uow: UnitOfWork) -> str:
    company = _company(uow)
    return (company.base_currency if company else None) or "INR"


def _policy(uow: UnitOfWork) -> ev.ExpensesPolicy:
    from app.platform.org.service import stored_or_default

    return stored_or_default(uow, ev.EXPENSES_POLICY.key)  # type: ignore[return-value]


def category_labels(uow: UnitOfWork) -> dict[str, str]:
    return {c.code: c.label for c in _policy(uow).categories}


def _label(labels: dict[str, str], code: str) -> str:
    return labels.get(code) or code.replace("_", " ").capitalize()


def _invalid(field: str, code: str) -> ValidationFailed:
    return ValidationFailed(code="validation_failed", errors=[{"loc": [field], "code": code}])


def _check_amount(amount: Decimal, currency: str) -> Decimal:
    if amount <= 0:
        raise _invalid("amount", "must_be_positive")
    if amount != quantize_money(amount, currency):
        raise _invalid("amount", f"at_most_{CURRENCY_EXPONENT[currency]}_decimals")
    return amount


def _check_date(uow: UnitOfWork, when: date) -> date:
    if when > today(uow):
        raise _invalid("expense_date", "in_future")
    return when


def _check_category(uow: UnitOfWork, code: str) -> str:
    if code not in category_labels(uow):
        raise _invalid("category", "unknown_category")
    return code


def _check_receipt(uow: UnitOfWork, file_id: uuid.UUID) -> uuid.UUID:
    from app.platform.files import service as files

    try:
        obj = files.get_readable(uow, file_id)
    except NotFound:
        raise _invalid("receipt_file_id", "file_not_found") from None
    if obj.kind not in RECEIPT_KINDS:
        raise _invalid("receipt_file_id", "receipt_must_be_image_or_pdf")
    return file_id


def _users(uow: UnitOfWork, ids: list[uuid.UUID | None]) -> dict[uuid.UUID, ExpenseUserRef]:
    from app.platform.identity.models import AppUser

    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = uow.session.execute(select(AppUser.id, AppUser.display_name).where(AppUser.id.in_(wanted))).all()
    return {r[0]: ExpenseUserRef(id=r[0], display_name=r[1]) for r in rows}


def _receipts(uow: UnitOfWork, ids: list[uuid.UUID | None]) -> dict[uuid.UUID, ClaimReceipt]:
    from app.platform.files.models import FileObject
    from app.platform.files.service import content_url

    wanted = {i for i in ids if i}
    if not wanted:
        return {}
    rows = uow.session.execute(
        select(FileObject.id, FileObject.original_name, FileObject.content_type)
        .where(FileObject.id.in_(wanted), FileObject.company_id == uow.actor.company_id)
    ).all()
    return {r[0]: ClaimReceipt(file_id=r[0], name=r[1], content_type=r[2], url=content_url(r[0])) for r in rows}


def _locked(uow: UnitOfWork, claim_id: uuid.UUID) -> ExpenseClaim:
    return uow.repo(ExpenseClaim).get(claim_id, for_update=True)


# ---- read models -----------------------------------------------------------------------------------------------------
def _reads(uow: UnitOfWork, claims: list[ExpenseClaim]) -> list[ClaimRead]:
    people = _users(uow, [u for c in claims for u in (c.owner_user_id, c.approved_by, c.rejected_by, c.paid_by)])
    receipts = _receipts(uow, [c.receipt_file_id for c in claims])
    labels = category_labels(uow)
    repo = uow.repo(ExpenseClaim)
    out = []
    for c in claims:
        caps = {k: Capability(**v) for k, v in repo.capabilities(c, CAPABILITY_ACTIONS).items()}
        transitions = [
            TransitionRead(action=action, to_status=to, requires_reason=action == ClaimAction.REJECT.value)
            for (frm, action), to in TRANSITIONS.items()
            if frm == c.status and caps[ACTION_PERMISSION[action]].allowed
        ]
        out.append(ClaimRead(
            id=c.id, claim_number=c.claim_number,
            claimant=people.get(c.owner_user_id) or ExpenseUserRef(id=c.owner_user_id, display_name=None),
            expense_date=c.expense_date, category=c.category, category_label=_label(labels, c.category),
            amount=Money(amount=quantize_money(Decimal(c.amount), c.currency), currency=c.currency),  # type: ignore[arg-type]
            description=c.description, receipt=receipts.get(c.receipt_file_id) if c.receipt_file_id else None,
            status=c.status, submitted_at=c.submitted_at,
            approved_by=people.get(c.approved_by) if c.approved_by else None, approved_at=c.approved_at,
            rejected_by=people.get(c.rejected_by) if c.rejected_by else None, rejected_at=c.rejected_at,
            rejection_reason=c.rejection_reason,
            paid_by=people.get(c.paid_by) if c.paid_by else None, paid_at=c.paid_at, paid_on=c.paid_on,
            payment_reference=c.payment_reference, created_at=c.created_at, version=c.version,
            capabilities=caps, allowed_transitions=transitions,
        ))
    return out


def read(uow: UnitOfWork, claim: ExpenseClaim) -> ClaimRead:
    return _reads(uow, [claim])[0]


def get_claim(uow: UnitOfWork, claim_id: uuid.UUID) -> ClaimRead:
    uow.actor.require(READ)
    return read(uow, uow.repo(ExpenseClaim).get(claim_id))


def list_claims(
    uow: UnitOfWork, *, mine: bool = False, status: list[str] | None = None, limit: int = 50, offset: int = 0
) -> Page[ClaimRead]:
    """Claims the actor may read, newest first: ``mine`` keeps the actor's own; ``status`` filters."""
    uow.actor.require(READ)
    stmt = uow.repo(ExpenseClaim).select()
    if mine:
        stmt = stmt.where(ExpenseClaim.owner_user_id == uow.actor.user_id)
    if status:
        stmt = stmt.where(ExpenseClaim.status.in_(status))
    total = int(uow.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    rows = list(uow.session.scalars(
        stmt.order_by(ExpenseClaim.created_at.desc(), ExpenseClaim.id.desc()).limit(limit).offset(offset)))
    return Page[ClaimRead](items=_reads(uow, rows), total=total, limit=limit, offset=offset)


def options(uow: UnitOfWork) -> ClaimOptions:
    uow.actor.require(CREATE)
    base = base_currency(uow)
    currencies = [base, *(c for c in CURRENCY_EXPONENT if c != base)]
    return ClaimOptions(categories=list(_policy(uow).categories), default_currency=base,  # type: ignore[arg-type]
                        currencies=currencies)  # type: ignore[arg-type]


# ---- commands --------------------------------------------------------------------------------------------------------
def create_claim(uow: UnitOfWork, data: ClaimCreate) -> ExpenseClaim:
    uow.actor.require(CREATE)
    if uow.actor.user_id is None:
        raise _invalid("claimant", "a_person_files_a_claim")
    currency = data.currency or base_currency(uow)
    claim = ExpenseClaim(
        id=uuid.uuid7(),
        company_id=uow.actor.company_id,
        claim_number="CLM",
        owner_user_id=uow.actor.user_id,
        expense_date=_check_date(uow, data.expense_date),
        category=_check_category(uow, data.category),
        amount=_check_amount(Decimal(data.amount), currency),
        currency=currency,
        description=data.description.strip() or data.description,
        receipt_file_id=_check_receipt(uow, data.receipt_file_id) if data.receipt_file_id else None,
        status=ClaimStatus.DRAFT.value,
    )
    claim.claim_number = uow.allocate_number(
        ev.CLAIM_SEQUENCE.key, document_date=today(uow), resource_type="expenses.claim", resource_id=claim.id,
    )
    uow.add(claim)
    uow.flush()
    uow.audit("expenses.claim.created", resource_type="expenses.claim", resource_id=claim.id,
              resource_label=claim.claim_number)
    if data.submit:
        _apply(uow, claim, ClaimTransition(action="submit", expected_version=claim.version))
    return claim


def update_claim(uow: UnitOfWork, claim_id: uuid.UUID, data: ClaimUpdate) -> ExpenseClaim:
    claim = _locked(uow, claim_id)
    if claim.status != ClaimStatus.DRAFT.value:
        raise InvalidTransition("Only a draft claim can be changed", code="claim_not_draft", allowed_transitions=[])
    uow.repo(ExpenseClaim).require_action(claim, "update")
    uow.expect_version(claim, data.expected_version)
    fields = data.model_fields_set - {"expected_version"}
    changed: list[str] = []
    currency = data.currency if "currency" in fields and data.currency else claim.currency
    if "expense_date" in fields and data.expense_date is not None:
        claim.expense_date = _check_date(uow, data.expense_date)
        changed.append("expense_date")
    if "category" in fields and data.category is not None:
        claim.category = _check_category(uow, data.category)
        changed.append("category")
    if ("amount" in fields and data.amount is not None) or currency != claim.currency:
        claim.amount = _check_amount(Decimal(data.amount if data.amount is not None else claim.amount), currency)
        claim.currency = currency
        changed.extend(["amount", "currency"])
    if "description" in fields and data.description is not None:
        claim.description = data.description.strip() or data.description
        changed.append("description")
    if "receipt_file_id" in fields:
        claim.receipt_file_id = _check_receipt(uow, data.receipt_file_id) if data.receipt_file_id else None
        changed.append("receipt_file_id")
    uow.flush()
    uow.audit("expenses.claim.updated", resource_type="expenses.claim", resource_id=claim.id,
              resource_label=claim.claim_number, details={"changed_fields": sorted(set(changed))})
    return claim


def transition(uow: UnitOfWork, claim_id: uuid.UUID, data: ClaimTransition) -> ExpenseClaim:
    claim = _locked(uow, claim_id)  # 404 outside the read scope
    return _apply(uow, claim, data)


def _apply(uow: UnitOfWork, claim: ExpenseClaim, data: ClaimTransition) -> ExpenseClaim:
    to = TRANSITIONS.get((claim.status, data.action))
    if to is None:
        allowed = [a for (frm, a) in TRANSITIONS if frm == claim.status]
        raise InvalidTransition(f"A {claim.status} claim cannot be {data.action}", allowed_transitions=allowed)
    uow.repo(ExpenseClaim).require_action(claim, ACTION_PERMISSION[data.action])  # 403 (scope, claimant rule)
    uow.expect_version(claim, data.expected_version)
    reason = (data.reason or "").strip() or None
    if data.action == ClaimAction.REJECT.value and reason is None:
        raise _invalid("reason", "required")
    now, frm = uow.now(), claim.status
    actor_id = uow.actor.user_id
    if data.action == ClaimAction.SUBMIT.value:
        claim.submitted_at = now
    elif data.action == ClaimAction.APPROVE.value:
        claim.approved_by, claim.approved_at = actor_id, now
    elif data.action == ClaimAction.REJECT.value:
        claim.rejected_by, claim.rejected_at, claim.rejection_reason = actor_id, now, reason
    elif data.action == ClaimAction.PAY.value:
        claim.paid_by, claim.paid_at, claim.paid_on = actor_id, now, today(uow)
        claim.payment_reference = (data.payment_reference or "").strip() or None
    claim.status = to
    uow.flush()
    uow.audit(f"expenses.claim.{TRANSITION_EVENTS[data.action].rsplit('.', 1)[1]}", resource_type="expenses.claim",
              resource_id=claim.id, resource_label=claim.claim_number, reason=reason,
              changes={"status": {"from": frm, "to": to}})
    uow.emit(TRANSITION_EVENTS[data.action], aggregate_id=claim.id, aggregate_version=claim.version, payload={
        "claim_id": str(claim.id), "claim_number": claim.claim_number, "owner_user_id": str(claim.owner_user_id),
        "category": claim.category, "version": claim.version,
    })
    return claim


# ---- files -----------------------------------------------------------------------------------------------------------
def file_access(uow: UnitOfWork, obj: object) -> bool | None:
    """A receipt is readable by whoever may read a claim that carries it."""
    file_id = getattr(obj, "id", None)
    referenced = uow.session.scalar(select(func.count(ExpenseClaim.id)).where(
        ExpenseClaim.company_id == uow.actor.company_id, ExpenseClaim.receipt_file_id == file_id))
    if not referenced:
        return None
    if not uow.actor.can(READ):
        return False
    visible = uow.repo(ExpenseClaim).select().where(ExpenseClaim.receipt_file_id == file_id)
    return bool(uow.session.scalar(select(func.count()).select_from(visible.subquery())))


# ---- public reader for the finance P&L -------------------------------------------------------------------------------
def paid_totals(uow: UnitOfWork, date_from: date, date_to: date, currency: str) -> PaidClaimTotals:
    """Paid claims with ``paid_on`` in [date_from, date_to]: totals per month (``YYYY-MM``) and category in
    ``currency``, and the count of paid claims in other currencies (never converted). A company-level aggregate: the
    caller authorises it (``finance.report.read``)."""
    base = (ExpenseClaim.company_id == uow.actor.company_id, ExpenseClaim.status == ClaimStatus.PAID.value,
            ExpenseClaim.paid_on >= date_from, ExpenseClaim.paid_on <= date_to)
    month = func.to_char(ExpenseClaim.paid_on, "YYYY-MM")
    rows = uow.session.execute(
        select(month, ExpenseClaim.category, func.sum(ExpenseClaim.amount))
        .where(*base, ExpenseClaim.currency == currency)
        .group_by(month, ExpenseClaim.category)
        .order_by(month, ExpenseClaim.category)
    ).all()
    labels = category_labels(uow)
    months: dict[str, list[CategoryTotal]] = defaultdict(list)
    for m, cat, total in rows:
        months[m].append(CategoryTotal(category=cat, label=_label(labels, cat), amount=quantize_money(Decimal(total), currency)))
    others = uow.session.execute(
        select(ExpenseClaim.currency, func.count()).where(*base, ExpenseClaim.currency != currency)
        .group_by(ExpenseClaim.currency)
    ).all()
    return PaidClaimTotals(currency=currency, months=dict(months), other_currencies={c: int(n) for c, n in others})  # type: ignore[arg-type]
