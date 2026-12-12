"""Expense claims over HTTP: the problem codes the screens rely on (404 outside scope, 403 for a visible claim the
caller may not act on, 409 for a wrong-status transition or a stale version, 422 for bad input), idempotent replays
and receipts readable only through a visible claim."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.http.deps import get_actor
from app.platform.authz.context import ActorContext
from tests.integration.catalogue.world import media_storage, upload_file  # noqa: F401
from tests.integration.expenses.world import ANANYA, KABIR, MEERA, NEHA, SAHIL, YESTERDAY, ExpWorld
from tests.integration.sales.http import api_app  # noqa: F401
from tests.unit.files.test_sniff import image_bytes

pytestmark = pytest.mark.db
API = "/api/v1/expenses"
PNG = image_bytes("PNG")


@pytest.fixture
def client(api_app: FastAPI, exp_world: ExpWorld) -> Iterator[TestClient]:  # noqa: F811
    def resolve(request: Request) -> ActorContext:
        persona = request.headers.get("x-test-persona", MEERA)
        return exp_world.actor(persona).with_(idempotency_key=request.headers.get("idempotency-key"))

    api_app.dependency_overrides[get_actor] = resolve
    try:
        with TestClient(api_app, headers={"Origin": get_settings().public_origin}) as c:
            yield c
    finally:
        api_app.dependency_overrides.clear()


def _as(persona: str, key: str | None = None) -> dict[str, str]:
    return {"x-test-persona": persona, "Idempotency-Key": key or str(uuid.uuid7())}


def _code(r: Any) -> tuple[int, str | None]:
    body = r.json() if r.headers.get("content-type", "").startswith("application/") else {}
    return r.status_code, body.get("code") if isinstance(body, dict) else None


def test_claim_lifecycle_and_problem_codes(client: TestClient, exp_world: ExpWorld, media_storage: object) -> None:  # noqa: F811
    receipt = upload_file(exp_world.actor(MEERA), PNG, "taxi.png")
    body = {"expense_date": YESTERDAY.isoformat(), "category": "travel", "amount": "640.00",
            "description": "Taxi to the showroom", "receipt_file_id": str(receipt)}
    key = str(uuid.uuid7())
    created = client.post(f"{API}/claims", json=body, headers=_as(MEERA, key))
    assert created.status_code == 201, created.text
    claim = created.json()
    assert claim["amount"] == {"amount": "640.00", "currency": "INR"} and claim["receipt"]["file_id"] == str(receipt)
    replay = client.post(f"{API}/claims", json=body, headers=_as(MEERA, key))
    assert replay.headers.get("Idempotent-Replayed") == "true" and replay.json()["id"] == claim["id"]
    cid, version = claim["id"], claim["version"]
    # a float amount is refused
    assert client.post(f"{API}/claims", json={**body, "amount": 12.5}, headers=_as(MEERA)).status_code == 422
    # outside scope: 404 for the claim and its receipt
    assert _code(client.get(f"{API}/claims/{cid}", headers=_as(NEHA)))[0] == 404
    assert client.get(f"/api/v1/files/{receipt}/content", headers=_as(NEHA)).status_code == 404
    assert client.get(f"/api/v1/files/{receipt}/content", headers=_as(SAHIL)).status_code == 200
    assert client.get(f"{API}/claims", params={"mine": "true"}, headers=_as(NEHA)).json()["total"] == 0
    # wrong status: 409; stale version: 409
    assert _code(client.post(f"{API}/claims/{cid}/transitions", json={"action": "approve", "expected_version": version},
                             headers=_as(SAHIL))) == (409, "invalid_transition")
    assert _code(client.post(f"{API}/claims/{cid}/transitions", json={"action": "submit", "expected_version": version + 3},
                             headers=_as(MEERA))) == (409, "version_conflict")
    submitted = client.post(f"{API}/claims/{cid}/transitions", json={"action": "submit", "expected_version": version},
                            headers=_as(MEERA)).json()
    assert submitted["status"] == "submitted"
    # visible but not theirs to decide: 403
    assert _code(client.post(f"{API}/claims/{cid}/transitions", json={"action": "approve", "expected_version": submitted["version"]},
                             headers=_as(ANANYA)))[0] == 403
    assert _code(client.post(f"{API}/claims/{cid}/transitions", json={"action": "reject", "expected_version": submitted["version"]},
                             headers=_as(SAHIL))) == (422, "validation_failed")
    approved = client.post(f"{API}/claims/{cid}/transitions", json={"action": "approve", "expected_version": submitted["version"]},
                           headers=_as(SAHIL)).json()
    assert approved["status"] == "approved"
    queue = client.get(f"{API}/claims", params={"status": "approved"}, headers=_as(ANANYA)).json()
    assert [c["id"] for c in queue["items"]] == [cid] and queue["items"][0]["capabilities"]["execute"]["allowed"]
    paid = client.post(f"{API}/claims/{cid}/transitions", json={"action": "pay", "expected_version": approved["version"]},
                       headers=_as(ANANYA)).json()
    assert paid["status"] == "paid" and paid["paid_by"]["id"] == str(exp_world.user_id(ANANYA))
    options = client.get(f"{API}/options", headers=_as(KABIR)).json()
    assert options["default_currency"] == "INR" and options["categories"][0] == {"code": "travel", "label": "Travel"}
