"""Source reader ``expenses.claim`` for tasks and briefings: number, claimant, category, status and the amount (as a
money fact); never the description beyond the record label or the rejection reason."""

from __future__ import annotations

import uuid
from decimal import Decimal

from app.core.errors import NotFound
from app.core.money import quantize_money
from app.modules.expenses.enums import ClaimStatus
from app.modules.expenses.models import ExpenseClaim
from app.modules.expenses.policies import READ, claim_path
from app.platform.sources import MoneyFact, SourceFacts
from app.platform.uow import UnitOfWork

OPEN = (ClaimStatus.SUBMITTED.value, ClaimStatus.APPROVED.value)


def read_claim_facts(uow: UnitOfWork, claim_id: uuid.UUID) -> SourceFacts | None:
    from app.modules.expenses.service import _users, category_labels

    try:
        claim = uow.repo(ExpenseClaim).get(claim_id)
    except NotFound:
        return None
    claimant = _users(uow, [claim.owner_user_id]).get(claim.owner_user_id)
    name = (claimant.display_name if claimant else None) or "a colleague"
    category = category_labels(uow).get(claim.category, claim.category)
    return SourceFacts(
        source_type="expenses.claim",
        source_id=claim.id,
        version=claim.version,
        label=f"{claim.claim_number} · {name}",
        status=claim.status,
        owner_user_id=claim.owner_user_id,
        branch_id=None,
        required_permission=READ,
        canonical_path=claim_path(claim),
        is_closed=claim.status not in OPEN,
        updated_at=claim.updated_at,
        facts={
            "claim_number": claim.claim_number,
            "claimant_name": name,
            "category": claim.category,
            "category_label": category,
            "expense_date": claim.expense_date.isoformat(),
        },
        money=[MoneyFact(amount=format(quantize_money(Decimal(claim.amount), claim.currency), "f"), currency=claim.currency)],
    )


READERS = {"expenses.claim": read_claim_facts}
