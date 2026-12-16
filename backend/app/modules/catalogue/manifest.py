"""Catalogue module manifest: models, policies, read API, product search provider, source reader, seed.

Permissions and events are registered centrally from the frozen catalogues (``authz``/``events`` manifests).
"""

from __future__ import annotations

from typing import Any

from app.modules.catalogue.policies import POLICIES
from app.modules.catalogue.search import PRODUCT_SEARCH
from app.modules.catalogue.tools import TOOLS
from app.platform.jobs.defs import JobDef, ScheduleDef
from app.platform.manifest import ModuleManifest
from app.seed.context import SeedContext, SeedDef


def _router() -> Any:
    from app.modules.catalogue.router import router

    return router


def _seed(ctx: SeedContext) -> None:
    from app.seed.world.catalogue import seed_catalogue

    seed_catalogue(ctx)


def _fetch_images_job(ctx: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Every 2 minutes: fetch a small batch of queued image links per active company (media_fetch.py).

    The job's own unit of work is left untouched until the runtime records the result: each step below uses its
    own short transaction, so no connection is held while images download."""
    from sqlalchemy import select

    from app.core.db.engine import session_factory
    from app.modules.catalogue.media_fetch import fetch_company, file_inbox, make_thumbnails
    from app.platform.org.models import Company

    with session_factory()() as s:
        companies = list(s.scalars(select(Company.id).where(Company.status == "active")))
    stored = failed = retry = thumbs = 0
    for company_id in companies:
        for summary in (file_inbox(company_id), fetch_company(company_id)):  # inbox first: no network involved
            stored, failed, retry = stored + summary.stored, failed + summary.failed, retry + summary.retry
        thumbs += make_thumbnails(company_id)  # small versions for product grids (no network beyond storage)
    return {"stored": stored, "failed": failed, "retry": retry, "thumbnails": thumbs}


def _on_load() -> None:
    from app.modules.catalogue.service import read_product_facts
    from app.platform.sources import register_reader

    register_reader("catalogue.product", read_product_facts)

    from app.modules.catalogue.media import file_access
    from app.platform.files.access import register_file_access

    register_file_access("catalogue.product_media", file_access)


MANIFEST = ModuleManifest(
    name="catalogue",
    models=("app.modules.catalogue.models",),
    policies=list(POLICIES),
    routers=[_router],
    search_providers=[PRODUCT_SEARCH],
    tools=list(TOOLS),
    seeds=[SeedDef(name="catalogue.world", order=30, run=_seed, slice_no=1)],
    on_load=_on_load,
    jobs=[JobDef("catalogue.fetch_url_images", _fetch_images_job, queue="default", max_attempts=2)],
    schedules=[ScheduleDef("catalogue.fetch_url_images", "catalogue.fetch_url_images", "interval",
                           interval_seconds=120)],
)
