"""Expense-claim record scope (permissions.md §7.9): ``expenses.claim.*`` on ``owner_user_id`` (the claimant).
Every member reads and edits their own claims; management and finance read every claim of the company.

Object rules: a claimant edits and submits only a draft; approving or rejecting needs a submitted claim and is
never done by the claimant; paying needs an approved claim. (Transitions from the wrong status answer 409 before
these rules are consulted: they shape ``capabilities``.)"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.modules.expenses.enums import ClaimStatus
from app.modules.expenses.models import ExpenseClaim
from app.platform.authz.context import ActorContext
from app.platform.authz.policy import Decision, ResourcePolicy

READ = "expenses.claim.read"
CREATE = "expenses.claim.create"
UPDATE = "expenses.claim.update"
APPROVE = "expenses.claim.approve"
PAY = "expenses.claim.execute"


def claim_rules(ctx: ActorContext, claim: Any) -> Mapping[str, Decision]:
    draft = claim.status == ClaimStatus.DRAFT.value
    submitted = claim.status == ClaimStatus.SUBMITTED.value
    mine = ctx.user_id is not None and ctx.user_id == claim.owner_user_id
    approved = claim.status == ClaimStatus.APPROVED.value
    return {
        "update": Decision(draft and mine, None if draft and mine else ("claim_not_draft" if not draft else "not_claimant")),
        "approve": Decision(
            submitted and not mine,
            None if submitted and not mine else ("claimant_cannot_approve" if mine else "claim_not_submitted"),
        ),
        "execute": Decision(approved, None if approved else "claim_not_approved"),
    }


def claim_path(claim: Any) -> str:
    view = {ClaimStatus.SUBMITTED.value: "?view=approve", ClaimStatus.APPROVED.value: "?view=pay"}.get(claim.status, "")
    return f"/finance/reimbursements{view}"


CLAIM_POLICY = ResourcePolicy(
    resource_type="expenses.claim",
    model=ExpenseClaim,
    permission_prefix="expenses.claim",
    owner_columns=("owner_user_id",),
    branch_column=None,
    business_key_column="claim_number",
    label=lambda c: f"{c.claim_number} · {c.description[:60]}",
    canonical_path=claim_path,
    rules=claim_rules,
    archived_column=None,
)

POLICIES = [CLAIM_POLICY]
