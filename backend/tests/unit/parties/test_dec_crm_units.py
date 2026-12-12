"""December scope L1, pure parts: market from country and from the sheet, the follow-up draft template and channel,
the live answer parser, and which catalogue changes reach the sales team. No database.

Spec: docs/superpowers/specs/2026-12-12-december-scope-design.md (L1)
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from app.modules.parties import follow_up as fu
from app.modules.parties import lead_import as li
from app.modules.parties.schemas import Market, market_for_country
from app.modules.tasks.rules.catalogue_notices import changes_of
from tests.unit.parties.test_lead_import_parse import HEADER, row


def test_market_follows_the_country() -> None:
    assert market_for_country("IN") is Market.DOMESTIC
    assert market_for_country(" in ") is Market.DOMESTIC
    assert market_for_country("DE") is Market.EXPORT
    assert market_for_country(None) is None and market_for_country("") is None


def _sheet_with_market(tmp_path: Path, *rows: tuple[list[object], object]) -> Path:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append([*HEADER, "Market"])
    for values, market in rows:
        ws.append([*values, market])
    path = tmp_path / "leads-market.xlsx"
    wb.save(path)
    return path


def test_sheet_market_column_wins_else_country(tmp_path: Path) -> None:
    sheet = li.parse_sheet(_sheet_with_market(
        tmp_path,
        (row(company="Mumbai Export House", country="India"), "Export"),
        (row(company="Pune Kitchens", country="India"), None),
        (row(company="Lyon Cuisine", country="France"), "DOM"),
        (row(company="Oslo Boards", country="Norway"), "somewhere"),
    ))
    assert [(r.company, r.market) for r in sheet.rows] == [
        ("Mumbai Export House", Market.EXPORT),
        ("Pune Kitchens", Market.DOMESTIC),
        ("Lyon Cuisine", Market.DOMESTIC),
        ("Oslo Boards", Market.EXPORT),
    ]
    assert [i.message for i in sheet.issues] == ["Market not understood, taken from the country: somewhere"]


def test_sheet_without_market_column_derives_it(tmp_path: Path) -> None:
    from tests.unit.parties.test_lead_import_parse import build

    sheet = li.parse_sheet(build(tmp_path, row(company="Chennai Trays", country="India"),
                                 row(company="Austin Boards", country="United States")))
    assert [r.market for r in sheet.rows] == [Market.DOMESTIC, Market.EXPORT]


def _facts(**extra: object) -> fu.DraftFacts:
    base: dict[str, object] = {
        "party_id": uuid.UUID(int=1), "lead_name": "Harbour Kitchen Supply", "stage": "contacted",
        "sender_name": "Meera Iyer", "sender_company": "Crown Decor (Demo)",
    }
    return fu.DraftFacts(**{**base, **extra})  # type: ignore[arg-type]


def test_channel_follows_history_then_contact_details() -> None:
    call = fu.PastActivity(kind="call", on=date(2026, 10, 1), outcome="Spoke", notes=None)
    whatsapp = fu.PastActivity(kind="whatsapp", on=date(2026, 9, 1), outcome=None, notes="Sent photos")
    assert fu.suggest_channel(_facts(activities=(call, whatsapp), contact_email="a@b.example")) == "whatsapp"
    assert fu.suggest_channel(_facts(contact_email="a@b.example", contact_phone="+1 555")) == "email"
    assert fu.suggest_channel(_facts(contact_phone="+1 555")) == "whatsapp"
    assert fu.suggest_channel(_facts()) == "call"


def test_template_is_deterministic_and_uses_the_facts() -> None:
    facts = _facts(
        stage="qualified", contact_name="Rosa Grant", requirement="Chopping boards for 40 outlets",
        interests=("lamikraft", "table_top"),
        activities=(fu.PastActivity(kind="call", on=date(2026, 10, 9), outcome="Asked for prices", notes=None),),
    )
    first = fu.template_draft(facts, "email")
    assert first == fu.template_draft(facts, "email")
    subject, body = first
    assert subject == "Following up on Lamikraft products and table tops"
    assert body.startswith("Dear Rosa,")
    assert "Following our call on 9 October 2026 (Asked for prices)." in body
    assert "You mentioned you are looking for: Chopping boards for 40 outlets." in body
    assert "Shall I prepare a quotation for you?" in body
    assert body.endswith("Meera Iyer\nCrown Decor (Demo)")
    _subject, call_body = fu.template_draft(facts, "call")
    assert call_body.startswith("Call Rosa Grant") and "- Their requirement: Chopping boards for 40 outlets" in call_body


def test_live_answer_parser_rejects_anything_incomplete() -> None:
    def resp(text: str, stop: str = "end_turn") -> SimpleNamespace:
        return SimpleNamespace(text=text, stop_reason=stop)

    good = '{"subject": "Samples", "body": "Dear Rosa, ...", "channel": "email"}'
    assert fu.parse_response(resp(good)) == ("Samples", "Dear Rosa, ...", "email")
    assert fu.parse_response(resp(good, "refusal")) is None
    assert fu.parse_response(resp("not json")) is None
    assert fu.parse_response(resp('{"subject": "", "body": "x", "channel": "email"}')) is None
    assert fu.parse_response(resp('{"subject": "a", "body": "x", "channel": "fax"}')) is None
    assert fu.parse_response(None) is None


def _event(kind: str, **payload: object) -> SimpleNamespace:
    return SimpleNamespace(event_type=kind, payload=payload)


def test_only_changes_sales_cares_about_notify() -> None:
    assert changes_of(_event("catalogue.product.created")) == ["new product"]
    assert changes_of(_event("catalogue.product.archived")) == ["archived"]
    assert changes_of(_event("catalogue.media.uploaded")) == ["photos"]
    assert changes_of(_event("catalogue.product.updated", changed_groups=["master"],
                             changed_fields=["decor_no", "product_name"])) == ["name", "decor"]
    assert changes_of(_event("catalogue.product.updated", changed_groups=["dimensions"], changed_fields=["size_mm"])) == ["size"]
    assert changes_of(_event("catalogue.product.updated", changed_groups=["dimensions", "specification"],
                             changed_fields=["specification"])) == ["specification"]
    assert changes_of(_event("catalogue.product.updated", changed_groups=["master"], changed_fields=["design_no"])) == [
        "design number"]
    # packaging, taxonomy, stock attributes and internal remarks are not news for sales
    assert changes_of(_event("catalogue.product.updated", changed_groups=["packaging"], changed_fields=["packaging"])) == []
    assert changes_of(_event("catalogue.product.updated", changed_groups=["master"], changed_fields=["internal_remarks"])) == []
