"""Expenses API (``/api/v1/expenses``): reimbursement claims (create with a receipt, edit a draft, submit, approve or
reject with a reason, mark paid) and the claim options (categories, currencies).

Commands accept ``Idempotency-Key`` (replays answer ``Idempotent-Replayed: true``). Services enforce scope and object
rules: 404 for a claim outside the caller's scope, 403 for a visible claim the caller may not act on (the claimant
never approves their own), 409 for a transition from the wrong status or a stale ``expected_version``."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Query, Response

from app.core.http.authz_decl import requires
from app.core.http.deps import Actor, IdempotencyKeyHeader
from app.core.http.pagination import MAX_LIMIT, Page
from app.modules.expenses import service as svc
from app.modules.expenses.enums import ClaimStatus
from app.modules.expenses.policies import APPROVE, CREATE, PAY, READ, UPDATE
from app.modules.expenses.schemas import ClaimCreate, ClaimOptions, ClaimRead, ClaimTransition, ClaimUpdate
from app.platform.idempotency.service import run_idempotent
from app.platform.uow import UnitOfWork

router = APIRouter(prefix="/expenses", tags=["expenses"])
REPLAYED = "Idempotent-Replayed"


def _run(actor: Actor, response: Response, operation: str, body: object, fn: Callable[[UnitOfWork], ClaimRead]) -> ClaimRead:
    with UnitOfWork(actor) as uow:
        payload = body.model_dump(mode="json") if hasattr(body, "model_dump") else body  # type: ignore[attr-defined]
        out, replayed = run_idempotent(uow, key=uow.actor.idempotency_key, operation=operation, body=payload,
                                       fn=lambda: fn(uow).model_dump(mode="json"))
    if replayed:
        response.headers[REPLAYED] = "true"
    return ClaimRead.model_validate(out)


@router.get("/options", openapi_extra=requires(CREATE))
def get_claim_options(actor: Actor) -> ClaimOptions:
    """The categories a claim can carry (the ``expenses_policy`` setting) and the currencies, base currency first."""
    with UnitOfWork(actor) as uow:
        return svc.options(uow)


@router.get("/claims", openapi_extra=requires(READ))
def list_claims(
    actor: Actor,
    mine: bool = False,
    status: Annotated[list[ClaimStatus] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ClaimRead]:
    """Claims the caller may read, newest first (``mine=true``: the caller's own). Rows carry ``capabilities`` and
    ``allowed_transitions`` so approve, reject and pay can be offered inline."""
    with UnitOfWork(actor) as uow:
        return svc.list_claims(uow, mine=mine, status=[s.value for s in status] if status else None,
                               limit=limit, offset=offset)


@router.post("/claims", status_code=201, openapi_extra=requires(CREATE))
def create_claim(actor: Actor, body: ClaimCreate, response: Response,
                 idempotency_key: IdempotencyKeyHeader = None) -> ClaimRead:
    """A new claim of the caller's own (a draft, or submitted at once with ``submit: true``)."""
    return _run(actor, response, "expenses.claim.create", body, lambda uow: svc.read(uow, svc.create_claim(uow, body)))


@router.get("/claims/{claim_id}", openapi_extra=requires(READ))
def get_claim(actor: Actor, claim_id: uuid.UUID) -> ClaimRead:
    with UnitOfWork(actor) as uow:
        return svc.get_claim(uow, claim_id)


@router.patch("/claims/{claim_id}", openapi_extra=requires(UPDATE))
def update_claim(actor: Actor, claim_id: uuid.UUID, body: ClaimUpdate, response: Response,
                 idempotency_key: IdempotencyKeyHeader = None) -> ClaimRead:
    """Edit the caller's own draft (date, category, amount, description, receipt)."""
    return _run(actor, response, f"expenses.claim.update:{claim_id}", body,
                lambda uow: svc.read(uow, svc.update_claim(uow, claim_id, body)))


@router.post("/claims/{claim_id}/transitions", openapi_extra=requires(UPDATE, APPROVE, PAY))
def transition_claim(actor: Actor, claim_id: uuid.UUID, body: ClaimTransition, response: Response,
                     idempotency_key: IdempotencyKeyHeader = None) -> ClaimRead:
    """``submit`` (the claimant's draft), ``approve`` / ``reject`` (with a reason; never the claimant), ``pay``
    (an approved claim; optional payment reference)."""
    return _run(actor, response, f"expenses.claim.transition:{claim_id}", body,
                lambda uow: svc.read(uow, svc.transition(uow, claim_id, body)))
