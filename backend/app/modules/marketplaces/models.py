"""Marketplace channels, listings (channel SKU -> product) and imported orders (module 5).

Spec: docs/superpowers/specs/2026-11-25-marketplace-sync-design.md. Credentials never live here: live adapters read
them from the environment (``LK_AMAZON_*``). December scope L2 (docs/superpowers/specs/2026-12-12-december-scope-design.md)
adds the per-channel low-stock rules, the listing stock state and the imported settlement reports.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db.base import Base, TenantEntity, VersionMixin

CHANNEL_KINDS = ("amazon", "flipkart", "pepperfry", "website")
ORDER_STATUSES = ("posted", "needs_attention", "cancelled")
STOCK_STATES = ("ok", "low_stock", "paused_low_stock")
SETTLEMENT_PARSERS = ("amazon", "flipkart", "generic")
LINE_KINDS = ("sale", "deduction", "other")


class MarketplaceChannel(TenantEntity, VersionMixin, Base):
    __tablename__ = "marketplaces_channel"

    code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    mode: Mapped[str] = mapped_column(String(10), nullable=False, default="demo")
    warehouse_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("inventory_warehouse.id", ondelete="RESTRICT"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sync_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    #: a listing whose free quantity is below this is flagged ``low_stock`` (December L2)
    flag_below: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal(10))
    #: below this the push sends 0 and the listing is ``paused_low_stock``
    pause_below: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False, default=Decimal(5))

    __table_args__ = (
        UniqueConstraint("company_id", "code", name="uq_marketplaces_channel_code"),
        CheckConstraint("kind IN ('amazon','flipkart','pepperfry','website')", name="kind_values"),
        CheckConstraint("mode IN ('demo','live')", name="mode_values"),
        CheckConstraint("code ~ '^[a-z][a-z0-9_]{1,29}$'", name="code_format"),
        CheckConstraint("pause_below >= 0 AND flag_below >= pause_below", name="stock_thresholds"),
    )


class MarketplaceListing(TenantEntity, VersionMixin, Base):
    __tablename__ = "marketplaces_listing"

    channel_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("marketplaces_channel.id", ondelete="RESTRICT"), nullable=False
    )
    product_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("catalogue_product.id", ondelete="RESTRICT"), nullable=False
    )
    channel_sku: Mapped[str] = mapped_column(String(80), nullable=False)
    #: ASIN, Flipkart listing id or website product id
    external_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    #: Amazon listings need the product type for the quantity patch
    product_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    push_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_pushed_qty: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    last_pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_push_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: set on every push from the channel's rules: ok / low_stock / paused_low_stock (NULL until the first push)
    stock_state: Mapped[str | None] = mapped_column(String(20), nullable=True)

    __table_args__ = (
        UniqueConstraint("company_id", "channel_id", "channel_sku", name="uq_marketplaces_listing_sku"),
        Index("ix_marketplaces_listing_product", "company_id", "product_id"),
        CheckConstraint("stock_state IS NULL OR stock_state IN ('ok','low_stock','paused_low_stock')",
                        name="stock_state_values"),
    )


class MarketplaceOrder(TenantEntity, Base):
    __tablename__ = "marketplaces_order"

    channel_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("marketplaces_channel.id", ondelete="RESTRICT"), nullable=False
    )
    external_order_id: Mapped[str] = mapped_column(String(80), nullable=False)
    ordered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    #: [{"sku", "quantity", "product_id" | null, "title"}]
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    attention_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    posting_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("inventory_stock_posting.id", ondelete="RESTRICT"), nullable=True
    )
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: the company GST bill raised for a registered buyer (finance invoice; meeting 2026-12-08), billed once
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("company_id", "channel_id", "external_order_id", name="uq_marketplaces_order_external"),
        Index("ix_marketplaces_order_invoice", "company_id", "invoice_id"),
        Index("ix_marketplaces_order_channel_time", "company_id", "channel_id", "ordered_at"),
        CheckConstraint("status IN ('posted','needs_attention','cancelled')", name="status_values"),
        CheckConstraint("(status = 'posted') = (posting_id IS NOT NULL)", name="posting_when_posted"),
    )


class MarketplaceSettlement(TenantEntity, Base):
    """One uploaded settlement report of a channel (Amazon flat file v2, Flipkart settlement report or the generic
    template). Totals are the signed sums of its lines in the report's currency; the file stays in platform storage."""

    __tablename__ = "marketplaces_settlement"

    channel_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("marketplaces_channel.id", ondelete="RESTRICT"), nullable=False
    )
    parser: Mapped[str] = mapped_column(String(20), nullable=False)
    #: the platform's settlement id when the report carries one (Amazon ``settlement-id``)
    external_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    period_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_file_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("file_object.id", ondelete="RESTRICT"), nullable=False
    )
    source_file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="RESTRICT"), nullable=True
    )
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False, default="INR")
    gross_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    deductions_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    other_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    net_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    unmapped_count: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        #: the same file is imported once per channel
        UniqueConstraint("company_id", "channel_id", "source_sha256", name="uq_marketplaces_settlement_file"),
        Index("ix_marketplaces_settlement_channel", "company_id", "channel_id", "created_at"),
        CheckConstraint("parser IN ('amazon','flipkart','generic')", name="parser_values"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        CheckConstraint("period_from IS NULL OR period_to IS NULL OR period_from <= period_to", name="period_order"),
    )


class MarketplaceSettlementLine(TenantEntity, Base):
    """One amount of a settlement: its heading exactly as the report wrote it (Commission, Ads, TCS ...)."""

    __tablename__ = "marketplaces_settlement_line"

    settlement_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("marketplaces_settlement.id", ondelete="CASCADE"), nullable=False
    )
    #: the physical row of the uploaded file
    row_no: Mapped[int] = mapped_column(Integer, nullable=False)
    order_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    channel_sku: Mapped[str | None] = mapped_column(String(80), nullable=True)
    #: the catalogue product the SKU maps to through the channel's listings; NULL = unmapped (or no SKU)
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("catalogue_product.id", ondelete="RESTRICT"), nullable=True
    )
    heading: Mapped[str] = mapped_column(String(120), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    #: units sold (negative for a refund) on the one line of each order item that carries them
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    posted_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    __table_args__ = (
        Index("ix_marketplaces_settlement_line_settlement", "company_id", "settlement_id"),
        CheckConstraint("kind IN ('sale','deduction','other')", name="kind_values"),
    )
