"""Marketplaces module manifest: models, API and the production sync schedule (live channels only)."""

from __future__ import annotations

from typing import Any

from app.platform.events.defs import Subscription
from app.platform.jobs.defs import JobDef, ScheduleDef
from app.platform.manifest import ModuleManifest

SYNC_JOB = "marketplaces.sync_live_channels"
#: quick push after a stock movement (only what changed, live channels only)
PUSH_JOB = "marketplaces.push_changed_stock"
#: the movements that change what a channel may sell: postings, their reversals, and reservations
STOCK_EVENTS = (
    "inventory.stock.posted",
    "inventory.posting.reversed",
    "inventory.reservation.created",
    "inventory.reservation.released",
)


def _router() -> Any:
    from app.modules.marketplaces.router import router

    return router


def _sync_job(ctx: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Every 15 minutes in production: sync each active live channel of each active company."""
    from sqlalchemy import select

    from app.modules.marketplaces import service
    from app.modules.marketplaces.models import MarketplaceChannel
    from app.platform.authz.context import ActorContext
    from app.platform.org.models import Company
    from app.platform.uow import UnitOfWork

    synced = 0
    for company_id in list(ctx.uow.session.scalars(select(Company.id).where(Company.status == "active"))):
        with UnitOfWork(ActorContext.system(company_id, reason=SYNC_JOB)) as uow:
            ids = list(uow.session.scalars(select(MarketplaceChannel.id).where(
                MarketplaceChannel.company_id == company_id, MarketplaceChannel.mode == "live",
                MarketplaceChannel.is_active.is_(True))))
        for channel_id in ids:
            with UnitOfWork(ActorContext.system(company_id, reason=SYNC_JOB)) as uow:
                service.sync_channel(uow, channel_id)
                synced += 1
    return {"channels": synced}


def _push_job(ctx: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Send one live channel the listings whose free quantity changed (queued by ``_on_stock_moved``)."""
    import uuid

    from app.modules.marketplaces import service
    from app.platform.authz.context import ActorContext
    from app.platform.uow import UnitOfWork

    company_id = ctx.uow.actor.company_id
    with UnitOfWork(ActorContext.system(company_id, reason=PUSH_JOB)) as uow:
        summary = service.push_changed_stock(uow, uuid.UUID(payload["channel_id"]))
    return {"listings_pushed": summary.listings_pushed, "errors": len(summary.push_errors), "error": summary.error}


def _on_stock_moved(uow: Any, event: Any) -> None:
    """Stock moved: queue a quick push for each live channel that ships from an affected warehouse.

    One job per (event, channel), so a retried handler never queues twice; the job itself sends only what changed."""
    import uuid

    from app.modules.marketplaces import service
    from app.platform.jobs.queue import enqueue

    payload = event.payload or {}
    raw = payload.get("warehouse_ids")
    if raw is None and payload.get("warehouse_id"):
        raw = [payload["warehouse_id"]]
    warehouses = [uuid.UUID(str(w)) for w in raw] if raw is not None else None
    for channel_id in service.channels_to_push(uow, warehouses):
        enqueue(uow, PUSH_JOB, {"channel_id": str(channel_id)}, dedupe_key=f"{PUSH_JOB}:{event.id}:{channel_id}",
                resource_type="marketplaces.channel", resource_id=channel_id)


def _on_load() -> None:
    from app.modules.marketplaces.settlements import file_access
    from app.platform.files.access import register_file_access

    register_file_access("marketplaces.settlement", file_access)


MANIFEST = ModuleManifest(
    name="marketplaces",
    models=("app.modules.marketplaces.models",),
    routers=[_router],
    on_load=_on_load,
    jobs=[JobDef(SYNC_JOB, _sync_job, queue="default", max_attempts=3),
          JobDef(PUSH_JOB, _push_job, queue="default", max_attempts=3)],
    subscriptions=[Subscription(event=name, handler_key=f"{PUSH_JOB}:{name}", handler=_on_stock_moved)
                   for name in STOCK_EVENTS],
    schedules=[ScheduleDef(SYNC_JOB, SYNC_JOB, "interval", interval_seconds=900, enabled_in_dev=False)],
)
