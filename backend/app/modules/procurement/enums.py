"""Procurement enumerations (varchar + CHECK in the migration, mirrored here; contract-tested)."""

from __future__ import annotations

from enum import StrEnum


class RequisitionStatus(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    REJECTED = "rejected"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class PurchaseOrderStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    ISSUED = "issued"
    PARTIALLY_RECEIVED = "partially_received"
    RECEIVED = "received"
    CLOSED = "closed"
    CANCELLED = "cancelled"


#: statuses in which the vendor still owes goods (receiving and the overdue sweep look only at these)
PO_OPEN_FOR_RECEIPT = frozenset(
    {PurchaseOrderStatus.APPROVED, PurchaseOrderStatus.ISSUED, PurchaseOrderStatus.PARTIALLY_RECEIVED}
)


class GoodsReceiptStatus(StrEnum):
    DRAFT = "draft"
    POSTED = "posted"
    CANCELLED = "cancelled"


class VendorBillStatus(StrEnum):
    DRAFT = "draft"
    MATCHED = "matched"
    MISMATCH = "mismatch"
    HANDED_OFF = "handed_off"
    CANCELLED = "cancelled"


class MatchStatus(StrEnum):
    PENDING = "pending"
    MATCHED = "matched"
    QTY_MISMATCH = "qty_mismatch"
    PRICE_VARIANCE = "price_variance"
    AMOUNT_MISMATCH = "amount_mismatch"


class PoTransitionAction(StrEnum):
    SUBMIT = "submit"
    APPROVE = "approve"
    REJECT = "reject"
    ISSUE = "issue"
    CLOSE = "close"
    CANCEL = "cancel"


class RequisitionAction(StrEnum):
    SUBMIT = "submit"
    APPROVE = "approve"
    REJECT = "reject"
    CANCEL = "cancel"
    CLOSE = "close"


class BillPaymentStatus(StrEnum):
    """From the bill's payment allocations against its total."""

    UNPAID = "unpaid"
    PART_PAID = "part_paid"
    PAID = "paid"


class PaymentMode(StrEnum):
    BANK_TRANSFER = "bank_transfer"
    CHEQUE = "cheque"
    UPI = "upi"
    CASH = "cash"
    OTHER = "other"


class PayableStep(StrEnum):
    """Where a vendor bill (or an advance) stands on the way to being paid."""

    #: recorded, not yet matched and handed off (approved for payment)
    TO_APPROVE = "to_approve"
    #: handed off, nothing paid
    TO_PAY = "to_pay"
    PART_PAID = "part_paid"
    PAID = "paid"
    #: money paid against a purchase order before its bill
    ADVANCES = "advances"
