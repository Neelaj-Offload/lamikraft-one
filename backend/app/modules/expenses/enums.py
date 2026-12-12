"""Expenses enumerations (varchar + CHECK in the migration)."""

from __future__ import annotations

from enum import StrEnum


class ClaimStatus(StrEnum):
    #: being written by the claimant; editable, not yet seen by an approver
    DRAFT = "draft"
    #: waiting for an approver (management, never the claimant)
    SUBMITTED = "submitted"
    #: approved: waiting to be paid (management or finance)
    APPROVED = "approved"
    #: refused with a reason (final)
    REJECTED = "rejected"
    #: reimbursed (final)
    PAID = "paid"


class ClaimAction(StrEnum):
    SUBMIT = "submit"
    APPROVE = "approve"
    REJECT = "reject"
    PAY = "pay"


#: (from status, action) -> to status
TRANSITIONS: dict[tuple[str, str], str] = {
    (ClaimStatus.DRAFT.value, ClaimAction.SUBMIT.value): ClaimStatus.SUBMITTED.value,
    (ClaimStatus.SUBMITTED.value, ClaimAction.APPROVE.value): ClaimStatus.APPROVED.value,
    (ClaimStatus.SUBMITTED.value, ClaimAction.REJECT.value): ClaimStatus.REJECTED.value,
    (ClaimStatus.APPROVED.value, ClaimAction.PAY.value): ClaimStatus.PAID.value,
}

#: the policy action (permission verb) each transition needs
ACTION_PERMISSION: dict[str, str] = {
    ClaimAction.SUBMIT.value: "update",
    ClaimAction.APPROVE.value: "approve",
    ClaimAction.REJECT.value: "approve",
    ClaimAction.PAY.value: "execute",
}
