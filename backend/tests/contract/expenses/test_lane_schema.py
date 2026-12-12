"""Expenses lane contracts: the status CHECK mirrors the StrEnum, ``expenses_claim`` has forced RLS, the emitted
events are catalogued with ids-only payloads, every expenses route declares a catalogued permission and the claim
transitions only ever leave ``draft``, ``submitted`` or ``approved``."""

from __future__ import annotations

import re

import pytest
from sqlalchemy import text

from app.modules.expenses import events as ev
from app.modules.expenses.enums import TRANSITIONS, ClaimStatus
from app.platform.authz.catalogue_data import PERMISSIONS
from app.platform.authz.context import ActorContext
from app.platform.events.catalogue_data import EVENTS
from app.platform.uow import UnitOfWork

FORBIDDEN_PAYLOAD = re.compile(r"amount|total|description|reason|reference|currency")


@pytest.mark.db
def test_status_check_and_forced_rls(db: None) -> None:
    with UnitOfWork(ActorContext.system(None)) as uow:
        definition = uow.session.execute(text(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = CAST('expenses_claim' AS regclass) "
            "AND conname = 'ck_expenses_claim_status_values'")).scalar_one()
        policies = set(uow.session.execute(text("SELECT tablename FROM pg_policies WHERE policyname = 'tenant_isolation'")).scalars())
        forced = set(uow.session.execute(text("SELECT relname FROM pg_class WHERE relforcerowsecurity")).scalars())
    assert set(re.findall(r"'([^']*)'", definition)) == {s.value for s in ClaimStatus}
    assert "expenses_claim" in policies and "expenses_claim" in forced


def test_events_are_catalogued_with_ids_only() -> None:
    catalogued = {e["name"]: e for e in EVENTS}
    for name in ev.EMITTED_EVENTS:
        assert name in catalogued, name
        assert not [f for f in catalogued[name]["fields"] if FORBIDDEN_PAYLOAD.search(f)], name


def test_routes_declare_catalogued_permissions() -> None:
    from app.modules.expenses.router import router

    keys = {p["key"] for p in PERMISSIONS}
    for route in router.routes:
        decl = (route.openapi_extra or {}).get("x-authz")  # type: ignore[attr-defined]
        assert decl and decl["kind"] == "permission", route
        assert set(decl["permissions"]) <= keys, route


def test_terminal_states_have_no_way_out() -> None:
    assert {frm for frm, _ in TRANSITIONS} == {"draft", "submitted", "approved"}
