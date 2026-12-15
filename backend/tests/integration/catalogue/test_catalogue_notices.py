"""Catalogue change notices to the sales team (December scope L1, rule family ``sales.catalogue_changes``).

A product change gives every sales user one inbox item per product per day; later changes the same day update it;
each person marks it seen or dismisses it on their own and the product-day does not come back for them. Changes that
do not matter to sales (packaging, remarks) and imports notify nobody.

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L1)
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from app.modules.catalogue import service as catalogue
from app.modules.catalogue.schemas import PackagingIn, ProductUpdate
from app.modules.tasks import service as tasks
from app.modules.tasks.models import Task
from app.platform.uow import UnitOfWork
from app.seed.world import keys
from tests.integration.catalogue.world import World
from tests.support import drain

pytestmark = pytest.mark.db

PRIYA, SAHIL, MEERA, NEHA, ARJUN, RAVI, KABIR, ANANYA = (
    keys.USERS.PRIYA, keys.USERS.SAHIL, keys.USERS.MEERA, keys.USERS.NEHA, keys.USERS.ARJUN, keys.USERS.RAVI,
    keys.USERS.KABIR, keys.USERS.ANANYA,
)
SALES_PEOPLE = (PRIYA, SAHIL, MEERA, NEHA, ARJUN)  # admin, management and sales; not ops, warehouse or finance


def _update(world: World, product_key: str, **fields: object) -> None:
    product_id = world.ref(product_key)
    version = catalogue.get_product(world.actor(PRIYA), product_id).version
    with UnitOfWork(world.actor(PRIYA)) as uow:
        catalogue.update_product(uow, product_id, ProductUpdate.model_validate({"expected_version": version, **fields}))
    drain()


def _notices(world: World, product_key: str, *, open_only: bool = True) -> dict[uuid.UUID, Task]:
    with UnitOfWork(world.actor(PRIYA)) as uow:
        stmt = select(Task).where(Task.kind == "catalogue_notice", Task.primary_ref_id == world.ref(product_key))
        if open_only:
            stmt = stmt.where(Task.state.in_(("open", "in_progress")))
        rows = list(uow.session.scalars(stmt.order_by(Task.created_at)))
        for r in rows:
            uow.session.expunge(r)
    return {r.assignee_user_id: r for r in rows}  # type: ignore[misc]


def test_a_product_change_reaches_each_sales_user_once_a_day(world: World) -> None:
    _update(world, "OAK_TRAY", product_name="Oak serving tray (large)")
    notices = _notices(world, "OAK_TRAY")
    assert set(notices) == {world.user_id(p) for p in SALES_PEOPLE}
    for person in (RAVI, KABIR, ANANYA):
        assert world.user_id(person) not in notices
    meera = notices[world.user_id(MEERA)]
    assert meera.title == "Catalogue changed: Oak serving tray (large)"
    assert meera.facts["changes"] == ["name"] and meera.owner_user_id == world.user_id(MEERA)

    # a second change the same day updates the same item: still one per person, now listing both changes
    _update(world, "OAK_TRAY", decor_name="Natural oak")
    again = _notices(world, "OAK_TRAY")
    assert len(again) == len(SALES_PEOPLE)
    assert again[world.user_id(MEERA)].id == meera.id
    assert again[world.user_id(MEERA)].facts["changes"] == ["name", "decor"]


def test_seen_or_dismissed_items_stay_closed_for_that_day(world: World) -> None:
    _update(world, "OAK_TRAY", product_name="Oak tray, seen test")
    notices = _notices(world, "OAK_TRAY")
    with UnitOfWork(world.actor(MEERA)) as uow:
        tasks.transition_task(uow, notices[world.user_id(MEERA)].id, action="complete")
    with UnitOfWork(world.actor(NEHA)) as uow:
        tasks.transition_task(uow, notices[world.user_id(NEHA)].id, action="dismiss", reason_code="not_relevant")
    _update(world, "OAK_TRAY", decor_name="Smoked oak")
    still_open = _notices(world, "OAK_TRAY")
    assert world.user_id(MEERA) not in still_open and world.user_id(NEHA) not in still_open
    assert still_open[world.user_id(SAHIL)].facts["changes"] == ["name", "decor"]
    closed = _notices(world, "OAK_TRAY", open_only=False)
    assert closed[world.user_id(MEERA)].state == "done" and closed[world.user_id(NEHA)].state == "dismissed"


def test_changes_sales_does_not_need_notify_nobody(world: World) -> None:
    _update(world, "OAK_TRAY", internal_remarks="Re-check the carton next batch")
    _update(world, "OAK_TRAY", packaging=PackagingIn.model_validate({"carton_qty": 12}))
    assert _notices(world, "OAK_TRAY", open_only=False) == {}


def test_imports_notify_nobody(world: World) -> None:
    from app.modules.tasks.rules.catalogue_notices import on_catalogue_event
    from app.modules.tasks.visibility import SourceCache
    from app.platform.events.models import DomainEvent

    product_id = world.ref("OAK_TRAY")
    event = DomainEvent(event_type="catalogue.product.updated", aggregate_type="catalogue.product",
                        aggregate_id=product_id,
                        payload={"product_id": str(product_id), "product_key": keys.PRODUCTS.OAK_TRAY,
                                 "changed_groups": ["master"], "changed_fields": ["product_name"], "origin": "import"})
    with UnitOfWork(world.actor(PRIYA)) as uow:
        assert list(on_catalogue_event(uow, event, SourceCache())) == []


def test_a_product_created_by_an_import_notifies_nobody(world: World) -> None:
    """The created event carries the import origin, so a bulk load (lk import marketplace-catalogue) is not news."""
    from app.modules.catalogue.schemas import ProductCreate, ProductOrigin

    category_id = catalogue.get_product(world.actor(PRIYA), world.ref("OAK_TRAY")).category.id
    with UnitOfWork(world.actor(PRIYA)) as uow:
        created = catalogue.create_product(uow, ProductCreate(
            product_key="IMPORTED-NOTICE-1", product_name="Imported board", category_id=category_id,
            origin=ProductOrigin.IMPORT, origin_ref="marketplace-catalogue:test"))
        product_id = created.product.id
    drain()
    with UnitOfWork(world.actor(PRIYA)) as uow:
        assert not list(uow.session.scalars(select(Task).where(Task.kind == "catalogue_notice",
                                                               Task.primary_ref_id == product_id)))
