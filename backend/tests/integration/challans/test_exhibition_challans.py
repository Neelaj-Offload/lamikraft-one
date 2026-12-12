"""Exhibition challans (December scope L3): a returnable Transfer into a warehouse's EXHIB location, with the
exhibition's name and dates; bringing the goods back on a Return challan moves the stock back and closes it.

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L3)
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.errors import ValidationFailed
from app.core.http.deps import get_actor
from app.modules.challans import documents
from app.modules.challans import service as challans
from app.modules.challans.schemas import (
    ChallanCreate,
    ChallanFilters,
    ChallanLineCreate,
    ChallanPurpose,
    ChallanType,
    DestinationType,
    LineType,
    ReturnType,
)
from app.modules.inventory import categories
from app.platform.authz.context import ActorContext
from app.seed.world import keys
from tests.integration.inventory.world import InvWorld, assert_ledger_consistent

pytestmark = pytest.mark.db
RAVI = keys.USERS.RAVI
FAIR = "India Design Week"


def _categories(w: InvWorld) -> categories.CategoryRow:
    page = categories.stock_by_category(w.actor(RAVI), categories.CategoryFilters(), limit=200)
    return next(
        r for r in page.items if r.product_id == w.ref("OAK_TRAY") and r.warehouse_id == w.warehouse_id
    )


def _exhibition(w: InvWorld, quantity: str = "5") -> uuid.UUID:
    with w.uow(RAVI) as uow:
        challan = challans.create_challan(
            uow,
            ChallanCreate(
                challan_type=ChallanType.TRANSFER,
                destination_type=DestinationType.WAREHOUSE,
                destination_warehouse_id=w.warehouse_id,
                purpose=ChallanPurpose.EXHIBITION,
                exhibition_name=FAIR,
                exhibition_starts_on=date(2026, 10, 20),
                exhibition_ends_on=date(2026, 10, 25),
                lines=[
                    ChallanLineCreate(
                        line_type=LineType.CATALOG, product_id=w.ref("OAK_TRAY"), quantity=Decimal(quantity)
                    )
                ],
            ),
        )
        return challan.id


def _codes(exc: ValidationFailed) -> set[tuple[str, str]]:
    return {(e["loc"][-1], e["code"]) for e in exc.extra["errors"]}


def test_exhibition_challan_moves_stock_to_exhib_and_back(inv_world: InvWorld) -> None:
    w = inv_world
    before = _categories(w)
    challan_id = _exhibition(w)
    draft = w.challan(RAVI, challan_id)
    # the exhibition names the challan and sets when the goods are due back
    assert (draft.purpose, draft.exhibition_name, draft.return_type) == (
        "exhibition",
        FAIR,
        ReturnType.RETURNABLE,
    )
    assert draft.destination_party == FAIR and draft.expected_return_date == date(2026, 10, 25)
    assert draft.exhibition_starts_on == date(2026, 10, 20)

    issued = w.transition_challan(RAVI, challan_id, "issue")
    assert issued.inventory_effect == "posting"
    after = _categories(w)
    assert Decimal(after.exhibition) == Decimal(before.exhibition) + 5
    assert Decimal(after.inventory) == Decimal(before.inventory) - 5

    # the list filter and the printed challan
    with w.uow(RAVI) as uow:
        listed = challans.list_challans(uow, ChallanFilters(purpose=ChallanPurpose.EXHIBITION))
        assert [c.id for c in listed.items] == [challan_id]
        assert listed.items[0].exhibition_name == FAIR
        challan, lines = challans.exportable(uow, challan_id)
        snapshot, _ = documents.current_snapshot(uow, challan, lines)
        printed = documents.print_data(snapshot)
        assert printed.exhibition is not None and printed.exhibition.name == FAIR
        assert printed.exhibition.ends_on == date(2026, 10, 25)
        assert documents.render_pdf(snapshot)[:4] == b"%PDF"

    # bringing it back: a Return challan to the warehouse moves the stock back and closes the exhibition challan
    line = issued.lines[0]
    with w.uow(RAVI) as uow:
        ret = challans.create_challan(
            uow,
            ChallanCreate(
                challan_type=ChallanType.RETURN,
                destination_type=DestinationType.WAREHOUSE,
                original_challan_id=challan_id,
                lines=[
                    ChallanLineCreate(
                        line_type=LineType.CATALOG,
                        product_id=w.ref("OAK_TRAY"),
                        quantity=Decimal(5),
                        original_line_id=line.id,
                    )
                ],
            ),
        )
        ret_id = ret.id
        assert ret.destination_party == FAIR
    w.transition_challan(RAVI, ret_id, "issue")
    back = _categories(w)
    assert (Decimal(back.exhibition), Decimal(back.inventory)) == (
        Decimal(before.exhibition),
        Decimal(before.inventory),
    )
    assert w.challan(RAVI, challan_id).status == "closed"
    assert_ledger_consistent(w)


def test_exhibition_rules(inv_world: InvWorld) -> None:
    w = inv_world
    with w.uow(RAVI) as uow:
        # an ordinary transfer never comes back
        with pytest.raises(ValidationFailed) as exc:
            challans.create_challan(
                uow,
                ChallanCreate(
                    challan_type=ChallanType.TRANSFER,
                    return_type=ReturnType.RETURNABLE,
                    destination_type=DestinationType.WAREHOUSE,
                    destination_party="Main Warehouse",
                ),
            )
        assert ("return_type", "return_type_not_allowed") in _codes(exc.value)
        # an exhibition challan names its exhibition, is a transfer and its dates are in order
        with pytest.raises(ValidationFailed) as exc:
            challans.create_challan(
                uow,
                ChallanCreate(
                    challan_type=ChallanType.SAMPLE,
                    destination_type=DestinationType.CUSTOMER,
                    destination_party="Someone",
                    purpose=ChallanPurpose.EXHIBITION,
                    exhibition_starts_on=date(2026, 10, 20),
                    exhibition_ends_on=date(2026, 10, 19),
                ),
            )
        assert {
            ("purpose", "exhibition_is_a_transfer"),
            ("exhibition_name", "required"),
            ("exhibition_ends_on", "before_start"),
        } <= _codes(exc.value)
        # a Return goes to a warehouse only when it brings exhibition goods back
        jw = w.ref(keys.CHALLAN_REFS.JOB_WORK)
        with pytest.raises(ValidationFailed) as exc:
            challans.create_challan(
                uow,
                ChallanCreate(
                    challan_type=ChallanType.RETURN,
                    destination_type=DestinationType.WAREHOUSE,
                    destination_party="Main Warehouse",
                    original_challan_id=jw,
                ),
            )
        assert ("destination_type", "destination_not_allowed") in _codes(exc.value)
        # exhibition fields on an ordinary challan are dropped
        plain = challans.create_challan(
            uow,
            ChallanCreate(
                challan_type=ChallanType.OUTWARD,
                destination_party="Nordhaus",
                exhibition_name="Not an exhibition",
            ),
        )
        assert plain.purpose is None and plain.exhibition_name is None


@pytest.fixture
def inv_client(api_app: FastAPI, inv_world: InvWorld) -> Iterator[TestClient]:
    """A client over the Slice-4 world as Ravi (operations)."""

    def resolve(request: Request) -> ActorContext:
        return inv_world.actor(RAVI).with_(idempotency_key=request.headers.get("idempotency-key"))

    api_app.dependency_overrides[get_actor] = resolve
    try:
        with TestClient(api_app, headers={"Origin": get_settings().public_origin}) as client:
            yield client
    finally:
        api_app.dependency_overrides.clear()


def test_exhibition_filter_over_http(inv_client: TestClient, inv_world: InvWorld) -> None:
    challan_client = inv_client
    challan_id = _exhibition(inv_world, "2")
    response = challan_client.get("/api/v1/challans/challans", params={"purpose": "exhibition"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["id"] for row in body["items"]] == [str(challan_id)]
    assert body["items"][0]["purpose"] == "exhibition"
    assert challan_client.get("/api/v1/challans/challans", params={"purpose": "fair"}).status_code == 422
