"""``sales.catalogue_changes``: tell the sales team when a product they sell changes (December scope L1).

Triggered by ``catalogue.product.created`` / ``.updated`` / ``.archived`` and the product media events (registered in
``tasks.rules.consumer``). A product change becomes one inbox item per sales user per product per day ("Catalogue
changed: …"): later changes the same day update that item's list of what changed instead of adding another. Each
person marks it seen or dismisses it on their own; once they have, the same product-day does not come back for them.
No email is sent (SMTP is not configured).

Who counts as a sales user: an active member who may create quotations and read products (the sales and management
templates, and admins). Imports, seeding and migrations notify nobody: a bulk load is not news.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

from sqlalchemy import select

from app.modules.tasks import responsibility
from app.modules.tasks.models import DueKind, IssueResolution, MemberRole, Task, TaskState
from app.modules.tasks.rules.outcome import Closure, IssueOutcome, MemberSpec, TaskSpec
from app.modules.tasks.visibility import SourceCache
from app.platform.events.models import DomainEvent
from app.platform.uow import UnitOfWork

FAMILY = "sales.catalogue_changes"
PRODUCT = "catalogue.product"
READ = "catalogue.product.read"
#: the permission that makes a member "sales" for this notice (besides reading products)
SALES_KEY = "sales.quote.create"
#: origins that never notify (bulk loads)
QUIET_ORIGINS = frozenset({"import", "seed", "migration"})
#: what changed, in display order
CHANGE_ORDER = ("new product", "name", "size", "decor", "design number", "specification", "photos", "archived")

EVENTS = (
    "catalogue.product.created",
    "catalogue.product.updated",
    "catalogue.product.archived",
    "catalogue.media.uploaded",
    "catalogue.media.deleted",
    "catalogue.media.primary_changed",
)


def issue_key(product_id: uuid.UUID, day: date) -> str:
    return f"catalogue:{product_id}:{day.isoformat()}"


def task_key(product_id: uuid.UUID, day: date, user_id: uuid.UUID) -> str:
    return f"catalogue:{product_id}:{day.isoformat()}:{user_id}"


def _uuid(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def changes_of(event: DomainEvent) -> list[str]:
    """What the event changed, in the words the notice uses; empty when nothing a salesperson cares about changed."""
    kind = event.event_type
    if kind == "catalogue.product.created":
        return ["new product"]
    if kind == "catalogue.product.archived":
        return ["archived"]
    if kind.startswith("catalogue.media."):
        return ["photos"]
    payload = event.payload or {}
    groups = {str(g) for g in payload.get("changed_groups") or []}
    fields = {str(f) for f in payload.get("changed_fields") or []}
    out: set[str] = set()
    if fields & {"product_name", "display_sku"}:
        out.add("name")
    if any(f.startswith("decor_") for f in fields):
        out.add("decor")
    if "design_no" in fields:
        out.add("design number")
    if "size_mm" in fields or ("dimensions" in groups and "specification" not in groups):
        out.add("size")
    if "specification" in groups or "specification" in fields:
        out.add("specification")
    return [c for c in CHANGE_ORDER if c in out]


def sales_recipients(uow: UnitOfWork) -> list[uuid.UUID]:
    """Active members who sell (``sales.quote.create``) and may read products."""
    out: list[uuid.UUID] = []
    for user_id in responsibility.active_member_ids(uow):
        actor = responsibility.member_actor(uow, user_id)
        if actor is not None and actor.can(SALES_KEY) and actor.can(READ):
            out.append(user_id)
    return out


def on_catalogue_event(uow: UnitOfWork, event: DomainEvent, cache: SourceCache) -> Iterator[IssueOutcome | None]:
    payload = event.payload or {}
    if payload.get("origin") in QUIET_ORIGINS:
        return
    product_id = _uuid(payload.get("product_id")) or (event.aggregate_id if event.aggregate_type == PRODUCT else None)
    changes = changes_of(event)
    if product_id is None or not changes:
        return
    day = responsibility.company_calendar(uow).work_date(event.occurred_at)
    yield derive_notice(uow, product_id, day, changes, event=event, cache=cache)


def _known_changes(uow: UnitOfWork, key: str) -> list[str]:
    from app.modules.tasks.issues import live_issue

    issue = live_issue(uow, key, for_update=False)
    if issue is None:
        return []
    return [str(c) for c in (issue.title_facts or {}).get("changes") or []]


def _seen_by(uow: UnitOfWork, product_id: uuid.UUID, day: date) -> set[str]:
    """Task keys of this product-day that a person already closed (seen or dismissed): never reopened the same day."""
    prefix = issue_key(product_id, day) + ":"
    rows = uow.session.scalars(
        select(Task.dedup_key).where(
            Task.company_id == uow.actor.company_id,
            Task.dedup_key.startswith(prefix, autoescape=True),
            Task.state.not_in((TaskState.OPEN.value, TaskState.IN_PROGRESS.value)),
        )
    )
    return set(rows)


def derive_notice(
    uow: UnitOfWork,
    product_id: uuid.UUID,
    day: date,
    changes: list[str],
    *,
    event: DomainEvent | None = None,
    cache: SourceCache | None = None,
) -> IssueOutcome | None:
    cache = cache or SourceCache()
    product = cache.read(uow, PRODUCT, product_id)
    if product is None:
        return None
    key = issue_key(product_id, day)
    merged = set(_known_changes(uow, key)) | set(changes)
    what = [c for c in CHANGE_ORDER if c in merged]
    name = product.facts.get("product_name") or product.label
    code = product.facts.get("product_key") or ""
    title = f"Catalogue changed: {name}"
    facts = {"product_name": name, "product_key": code, "changes": what, "day": day.isoformat()}
    seen = _seen_by(uow, product_id, day)
    tasks = [
        TaskSpec(
            dedup_key=task_key(product_id, day, user_id),
            kind="catalogue_notice",
            title=title,
            completion_check="assertion",
            required_permission=READ,
            facts=facts,
            primary_ref_type=PRODUCT,
            primary_ref_id=product_id,
            primary_ref_version=product.version,
            owner_user_id=user_id,
            assignee_user_id=user_id,
            due_kind=DueKind.NONE.value,
            scope_owner_id=user_id,
        )
        for user_id in sales_recipients(uow)
        if task_key(product_id, day, user_id) not in seen
    ]
    return IssueOutcome(
        issue_key=key,
        family=FAMILY,
        root_ref_type=PRODUCT,
        root_ref_id=product_id,
        title=title,
        title_facts=facts,
        required_permission=READ,
        members=[
            MemberSpec(
                key=f"product:{product_id}",
                ref_type=PRODUCT,
                ref_id=product_id,
                ref_version=product.version,
                label=product.label,
                facts={"product_name": name, "product_key": code},
                required_permission=READ,
                role=MemberRole.ROOT.value,
            )
        ],
        tasks=tasks,
        closure=Closure(TaskState.DONE.value, {"reason": "superseded"}),
        resolution=IssueResolution.COMPLETED.value,
        first_seen_at=event.occurred_at if event is not None else None,
        root_version=product.version,
    )
