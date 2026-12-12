"""December scope L1 on real PostgreSQL: the domestic/export market on leads and customers (create, edit, filter,
import) and follow-up drafts (Demo template, the live provider seam, scope and permission checks).

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L1)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app.core.errors import Conflict, Forbidden, NotConfigured, NotFound
from app.modules.agents.models import AiCallLog
from app.modules.agents.providers.base import ModelResponse, ProviderError, TextBlock
from app.modules.parties import activities, follow_up
from app.modules.parties import lead_import as li
from app.modules.parties import service as parties
from app.modules.parties.models import Party
from app.modules.parties.schemas import (
    ActivityCreate,
    FollowUpDraftRequest,
    Market,
    PartyCreate,
    PartyDetail,
    PartyFilters,
    PartyUpdate,
)
from app.platform.uow import UnitOfWork
from app.seed.world import keys
from tests.integration.catalogue.world import World
from tests.unit.parties.test_lead_import_parse import build, row

pytestmark = pytest.mark.db

PRIYA, SAHIL, MEERA, NEHA, RAVI = keys.USERS.PRIYA, keys.USERS.SAHIL, keys.USERS.MEERA, keys.USERS.NEHA, keys.USERS.RAVI


def _party(world: World, name: str, country: str = "US", user: str = MEERA, **extra: object) -> PartyDetail:
    body = {"legal_name": name, "country_code": country, "default_currency": "INR" if country == "IN" else "USD",
            "roles": ["customer"], "status": "prospect", **extra}
    with UnitOfWork(world.actor(user)) as uow:
        return parties.create_party(uow, PartyCreate.model_validate(body))


def _names(world: World, user: str = SAHIL, **filters: object) -> set[str]:
    page = parties.list_parties(world.actor(user), PartyFilters.model_validate(filters), limit=200)
    return {p.display_name for p in page.items}


# ---- market --------------------------------------------------------------------------------------------------
def test_market_is_set_on_create_edited_cleared_and_filtered(world: World) -> None:
    pune = _party(world, "Market Pune Kitchens", "IN", market="domestic")
    oslo = _party(world, "Market Oslo Boards", "NO", market="export")
    unset = _party(world, "Market Unset Traders", "AE")
    assert (pune.market, oslo.market, unset.market) == (Market.DOMESTIC, Market.EXPORT, None)

    domestic = _names(world, market="domestic", q="Market")
    export = _names(world, market="export", q="Market")
    assert domestic == {"Market Pune Kitchens"} and export == {"Market Oslo Boards"}
    assert "Market Unset Traders" in _names(world, q="Market")

    with UnitOfWork(world.actor(MEERA)) as uow:
        edited = parties.update_party(uow, unset.id, PartyUpdate(expected_version=unset.version, market=Market.EXPORT))
    assert edited.market == Market.EXPORT and edited.version == unset.version + 1
    assert _names(world, market="export", q="Market") == {"Market Oslo Boards", "Market Unset Traders"}
    with UnitOfWork(world.actor(MEERA)) as uow:
        cleared = parties.update_party(uow, unset.id, PartyUpdate.model_validate(
            {"expected_version": edited.version, "market": None}))
    assert cleared.market is None
    # the list row carries it too
    page = parties.list_parties(world.actor(MEERA), PartyFilters(q="Market Pune"), limit=10)
    assert [p.market for p in page.items] == [Market.DOMESTIC]


def test_market_filter_respects_read_scope(world: World) -> None:
    _party(world, "Scope Delhi Mart", "IN", user=NEHA, market="domestic")
    assert "Scope Delhi Mart" not in _names(world, user=MEERA, market="domestic")  # Meera reads her own leads only
    assert "Scope Delhi Mart" in _names(world, user=SAHIL, market="domestic")


def test_import_sets_market_from_column_or_country_and_fills_it_later(world: World, tmp_path: Path) -> None:
    owners = {li.owner_key("Owner One"): world.user_id(MEERA)}
    path = build(tmp_path, row(company="Import Chennai Trays", country="India", owner="Owner One"),
                 row(company="Import Austin Boards", country="United States", owner="Owner One"))
    with UnitOfWork(world.actor(PRIYA)) as uow:
        report = li.apply_rows(uow, li.parse_sheet(path), owners)
    assert len(report.created) == 2
    with UnitOfWork(world.actor(PRIYA)) as uow:
        markets = dict(uow.session.execute(select(Party.legal_name, Party.market).where(
            Party.legal_name.in_(("Import Chennai Trays", "Import Austin Boards")))).all())
        assert markets == {"Import Chennai Trays": "domestic", "Import Austin Boards": "export"}
        chennai = uow.session.scalars(select(Party).where(Party.legal_name == "Import Chennai Trays")).one()
        chennai_id, version = chennai.id, chennai.version
    # cleared in the app, a re-run fills it again (it only fills what is empty)
    with UnitOfWork(world.actor(PRIYA)) as uow:
        parties.update_party(uow, chennai_id, PartyUpdate.model_validate({"expected_version": version, "market": None}))
    with UnitOfWork(world.actor(PRIYA)) as uow:
        again = li.apply_rows(uow, li.parse_sheet(path), owners)
    assert len(again.updated) == 1 and len(again.unchanged) == 1
    detail = parties.get_party(world.actor(PRIYA), chennai_id)
    assert detail.market == Market.DOMESTIC


# ---- follow-up drafts ----------------------------------------------------------------------------------------
def _with_history(world: World, name: str = "Draft Harbour Supply") -> PartyDetail:
    lead = _party(world, name, requirement="Chopping boards for 40 outlets", interests=["lamikraft"],
                  contacts=[{"name": "Rosa Grant", "email": "rosa@harbour.example", "is_primary": True}])
    with UnitOfWork(world.actor(MEERA)) as uow:
        activities.log_activity(uow, lead.id, ActivityCreate(kind="email", outcome="Sent the catalogue"))  # type: ignore[arg-type]
    return parties.get_party(world.actor(MEERA), lead.id)


def test_demo_draft_is_labelled_deterministic_and_sends_nothing(world: World) -> None:
    lead = _with_history(world)
    assert lead.capabilities["draft_follow_up"].allowed
    first = follow_up.draft_follow_up(world.actor(MEERA), lead.id, FollowUpDraftRequest())
    again = follow_up.draft_follow_up(world.actor(MEERA), lead.id, FollowUpDraftRequest())
    assert first == again
    assert (first.provider, first.label, first.is_demo, first.channel) == ("demo", "Demo", True, "email")
    assert first.body.startswith("Dear Rosa,") and "Chopping boards for 40 outlets" in first.body
    assert "Sent the catalogue" in first.body and "Best regards,\nMeera Iyer" in first.body
    assert set(first.based_on) >= {"stage", "requirement", "interests", "last_activity", "contact"}
    whatsapp = follow_up.draft_follow_up(world.actor(MEERA), lead.id, FollowUpDraftRequest(channel="whatsapp"))
    assert whatsapp.channel == "whatsapp" and whatsapp.body.startswith("Hello Rosa,")
    # nothing was written: the party did not change and no activity was added
    after = parties.get_party(world.actor(MEERA), lead.id)
    assert after.version == lead.version
    page = activities.list_activities(world.actor(MEERA), lead.id, cursor=None, limit=10)
    assert len(page.items) == 1


def test_draft_needs_scope_activity_permission_and_a_lead(world: World) -> None:
    lead = _with_history(world, "Draft Scope Foods")
    with pytest.raises(NotFound):  # Neha cannot see Meera's lead
        follow_up.draft_follow_up(world.actor(NEHA), lead.id, FollowUpDraftRequest())
    with pytest.raises(Forbidden):  # operations reads parties but logs no sales activity
        follow_up.draft_follow_up(world.actor(RAVI), lead.id, FollowUpDraftRequest())
    with UnitOfWork(world.actor(SAHIL)) as uow:
        vendor = parties.create_party(uow, PartyCreate.model_validate(
            {"legal_name": "Draft Board Mill", "country_code": "IN", "default_currency": "INR", "roles": ["vendor"]}))
    with pytest.raises(Conflict) as excinfo:
        follow_up.draft_follow_up(world.actor(SAHIL), vendor.id, FollowUpDraftRequest())
    assert excinfo.value.code == "not_a_lead"


class _FakeClaude:
    name = "anthropic"
    label = "Claude"

    def __init__(self, text: str | None = None, error: Exception | None = None) -> None:
        self.text, self.error, self.requests = text, error, []  # type: list[Any]

    def generate(self, request: Any) -> ModelResponse:
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        return ModelResponse(provider="anthropic", model="claude-haiku-5-5", stop_reason="end_turn",
                             content=(TextBlock(self.text or ""),))


def _live(monkeypatch: pytest.MonkeyPatch, fake: _FakeClaude | None, *, key: bool = True) -> None:
    from app.modules.agents import providers

    monkeypatch.setattr(providers, "ai_mode", lambda: "live")
    monkeypatch.setattr(providers, "key_missing", lambda: not key)
    if fake is not None:
        monkeypatch.setattr(follow_up, "_live_provider", lambda: fake)


def _calls(world: World) -> int:
    with UnitOfWork(world.actor(PRIYA)) as uow:
        return len(list(uow.session.scalars(select(AiCallLog.id).where(AiCallLog.user_id == world.user_id(MEERA)))))


def test_live_draft_uses_claude_logs_the_call_and_marks_notes_untrusted(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    lead = _with_history(world, "Draft Live Harbour")
    fake = _FakeClaude('{"subject": "Your boards", "body": "Dear Rosa, shall I send samples? Meera", "channel": "email"}')
    _live(monkeypatch, fake)
    before = _calls(world)
    draft = follow_up.draft_follow_up(world.actor(MEERA), lead.id, FollowUpDraftRequest())
    assert (draft.provider, draft.label, draft.is_demo) == ("anthropic", "Claude", False)
    assert (draft.subject, draft.channel) == ("Your boards", "email")
    assert _calls(world) == before + 1
    sent = fake.requests[0].messages[0].content[0].text
    assert '"untrusted": true' in sent and "Chopping boards for 40 outlets" in sent
    assert fake.requests[0].task_class == "phrasing" and fake.requests[0].output_schema == follow_up.SCHEMA


def test_live_outage_gives_standard_wording_and_missing_key_fails_visibly(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    lead = _with_history(world, "Draft Outage Foods")
    _live(monkeypatch, _FakeClaude(error=ProviderError("down", code="provider_unavailable")))
    draft = follow_up.draft_follow_up(world.actor(MEERA), lead.id, FollowUpDraftRequest())
    assert (draft.provider, draft.label, draft.fallback_reason) == ("template", "Standard wording", "provider_unavailable")
    assert draft.subject, draft.body
    _live(monkeypatch, _FakeClaude("not json"))
    assert follow_up.draft_follow_up(world.actor(MEERA), lead.id, FollowUpDraftRequest()).fallback_reason == "unparseable"
    _live(monkeypatch, None, key=False)
    with pytest.raises(NotConfigured):
        follow_up.draft_follow_up(world.actor(MEERA), lead.id, FollowUpDraftRequest())


def test_draft_route_is_declared_with_both_permissions() -> None:
    from app.main import create_app

    paths = create_app().openapi()["paths"]
    post = paths["/api/v1/parties/parties/{party_id}/follow-up-draft"]["post"]
    assert post["x-authz"] == {"kind": "permission", "permissions": ["parties.party.read", "parties.activity.create"]}
