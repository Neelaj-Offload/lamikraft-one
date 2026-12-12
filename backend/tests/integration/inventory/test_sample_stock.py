"""SAMPLE-category stock per product for the samples overview (December scope L1).

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L1)
"""

from __future__ import annotations

from decimal import Decimal
from types import MappingProxyType

import pytest
from sqlalchemy import select

from app.core.errors import Forbidden
from app.modules.inventory import documents
from app.modules.inventory import service as inventory
from app.modules.inventory.models import Location
from app.modules.inventory.schemas import RelocationCreate
from app.modules.sales import service as sales
from app.platform.uow import UnitOfWork
from app.seed.world import keys
from tests.integration.inventory.world import InvWorld

pytestmark = pytest.mark.db
RAVI, SAHIL, KABIR = keys.USERS.RAVI, keys.USERS.SAHIL, keys.USERS.KABIR


def test_sample_stock_per_product_feeds_the_overview(inv_world: InvWorld) -> None:
    w = inv_world
    with w.system() as uow:
        stock = inventory.default_location(uow, w.warehouse_id).id
        sample = uow.session.scalars(select(Location.id).where(Location.warehouse_id == w.warehouse_id,
                                                               Location.code == "SAMPLE")).one()
    with w.uow(RAVI) as uow:
        before = {r[0]: r[3] for r in inventory.sample_stock_by_product(uow)}
        documents.relocate(uow, RelocationCreate(product_id=w.ref("OAK_TRAY"), from_location_id=stock, to_location_id=sample,
                                                 quantity=Decimal(3), unit="pcs"))
    with w.uow(RAVI) as uow:
        rows = inventory.sample_stock_by_product(uow)
    oak = next(r for r in rows if r[0] == w.ref("OAK_TRAY"))
    assert oak[1] == keys.PRODUCTS.OAK_TRAY and oak[3] == before.get(w.ref("OAK_TRAY"), Decimal(0)) + 3
    assert all(r[3] > 0 for r in rows)

    with w.uow(SAHIL) as uow:
        overview = sales.sample_overview(uow)
    assert overview.stock is not None
    row = next(s for s in overview.stock if s.product_id == w.ref("OAK_TRAY"))
    assert Decimal(row.on_hand) == oak[3] and row.product_key == keys.PRODUCTS.OAK_TRAY

    actor = w.actor(KABIR)
    no_stock = actor.with_(permissions=MappingProxyType(
        {k: v for k, v in actor.permissions.items() if k != "inventory.stock.read"}))
    with pytest.raises(Forbidden), UnitOfWork(no_stock) as uow:
        inventory.sample_stock_by_product(uow)
