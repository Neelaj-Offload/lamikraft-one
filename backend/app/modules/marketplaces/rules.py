"""``ops.marketplace_low_stock`` (events.md §4, meeting of 2026-12-08): tell operations when a product runs low online.

"Agar tumhara online me stock 10 se kam ho gaya, wo automatically flag kar dega … ki at least next production wala part
ready ho jaye": below a channel's ``flag_below`` the product needs its next production run started. One issue per
product while any active listing of it, on any active channel, is ``low_stock`` or ``paused_low_stock``; its one task
("Plan more … ") is offered to the members who run the channels (``marketplaces.channel.run``: management and
operations). When every listing is back to ``ok`` the task closes and the issue resolves by itself.

Triggered by ``marketplaces.listing.stock_state_changed`` through the ``tasks.rules`` consumer; the listings are
re-read each time, so replays and out-of-order events change nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

from sqlalchemy import select

from app.modules.marketplaces.models import MarketplaceChannel, MarketplaceListing
from app.modules.tasks import responsibility
from app.modules.tasks.models import DueKind, IssueResolution, MemberRole, TaskState
from app.modules.tasks.rules.outcome import Closure, IssueOutcome, MemberSpec, TaskSpec
from app.modules.tasks.visibility import SourceCache
from app.platform.events.models import DomainEvent
from app.platform.uow import UnitOfWork

FAMILY = "ops.marketplace_low_stock"
EVENTS = ("marketplaces.listing.stock_state_changed",)
PRODUCT = "catalogue.product"
READ = "marketplaces.channel.read"
RUN = "marketplaces.channel.run"
LOW_STATES = ("low_stock", "paused_low_stock")


def issue_key(product_id: uuid.UUID) -> str:
    return f"marketplace_low:{product_id}"


def _uuid(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def holders(uow: UnitOfWork, key: str) -> tuple[uuid.UUID, ...]:
    """Active members holding ``key`` (evaluated as each member)."""
    out = []
    for user_id in responsibility.active_member_ids(uow):
        actor = responsibility.member_actor(uow, user_id)
        if actor is not None and actor.can(key):
            out.append(user_id)
    return tuple(out)


def low_listings(uow: UnitOfWork, product_id: uuid.UUID) -> list[dict[str, Any]]:
    """The product's active listings that are low or paused, on active channels: channel, SKU, state, last quantity."""
    rows = uow.session.execute(
        select(MarketplaceChannel.name, MarketplaceListing.channel_sku, MarketplaceListing.stock_state,
               MarketplaceListing.last_pushed_qty)
        .join(MarketplaceChannel, MarketplaceChannel.id == MarketplaceListing.channel_id)
        .where(MarketplaceListing.company_id == uow.actor.company_id, MarketplaceListing.product_id == product_id,
               MarketplaceListing.is_active.is_(True), MarketplaceChannel.is_active.is_(True),
               MarketplaceListing.stock_state.in_(LOW_STATES))
        .order_by(MarketplaceChannel.name, MarketplaceListing.channel_sku)
    ).all()
    return [{"channel": name, "sku": sku, "state": state,
             "quantity": None if qty is None else format(qty.normalize(), "f")} for name, sku, state, qty in rows]


def on_stock_state_event(uow: UnitOfWork, event: DomainEvent, cache: SourceCache) -> Iterator[IssueOutcome | None]:
    product_id = _uuid((event.payload or {}).get("product_id"))
    if product_id is not None:
        yield derive_low_stock(uow, product_id, event=event, cache=cache)


def derive_low_stock(uow: UnitOfWork, product_id: uuid.UUID, *, event: DomainEvent | None = None,
                     cache: SourceCache | None = None) -> IssueOutcome | None:
    from app.modules.tasks.rules.families import _closing_outcome

    key = issue_key(product_id)
    cache = cache or SourceCache()
    product = cache.read(uow, PRODUCT, product_id)
    low = low_listings(uow, product_id) if product is not None else []
    if not low:  # back to ok everywhere (or the product is gone): close whatever is open
        return _closing_outcome(uow, key, Closure(TaskState.DONE.value, {"reason": "stock_back_to_ok"}),
                                IssueResolution.COMPLETED.value)
    assert product is not None
    name = product.facts.get("product_name") or product.label
    code = product.facts.get("product_key") or ""
    paused = [row for row in low if row["state"] == "paused_low_stock"]
    where = ", ".join(sorted({row["channel"] for row in low}))
    title = f"Low on the marketplaces: {name}" + (" (listing paused)" if paused else "")
    facts = {"product_name": name, "product_key": code, "channels": where, "listings": low,
             "paused": len(paused)}
    candidates = holders(uow, RUN)
    queue = None if candidates else responsibility.resolve(uow, FAMILY, []).queue_code
    task = TaskSpec(
        dedup_key=f"{key}:plan", kind="marketplace_low_stock", title=f"Plan more {name}: low on {where}",
        completion_check="assertion", required_permission=READ, facts=facts, primary_ref_type=PRODUCT,
        primary_ref_id=product_id, primary_ref_version=product.version, queue_code=queue,
        due_kind=DueKind.SOFT.value, due_at=uow.now(), candidates=candidates,
    )
    return IssueOutcome(
        issue_key=key, family=FAMILY, root_ref_type=PRODUCT, root_ref_id=product_id, title=title,
        title_facts=facts, required_permission=READ,
        members=[MemberSpec(
            key=f"product:{product_id}", ref_type=PRODUCT, ref_id=product_id, ref_version=product.version,
            label=product.label, facts={"product_name": name, "product_key": code}, required_permission=READ,
            role=MemberRole.ROOT.value,
        )],
        tasks=[task],
        closure=Closure(TaskState.DONE.value, {"reason": "stock_back_to_ok"}),
        resolution=IssueResolution.COMPLETED.value,
        first_seen_at=event.occurred_at if event is not None else None,
        root_version=product.version,
    )
