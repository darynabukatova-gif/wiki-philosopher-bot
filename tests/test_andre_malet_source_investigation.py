from copy import deepcopy
from hashlib import sha256
import json

import pytest

from wiki_philosopher_bot.andre_malet_source_investigation import (
    build_investigation, fetch_current_summary, find_target,
)
from wiki_philosopher_bot.database_schema import make_empty_database_entry, serialize_database_entries


STORED = "André Malet (1920-1989) was a French philosopher."


def record():
    entry = make_empty_database_entry("André Malet (philosopher)")
    entry["display_title"] = "André Malet"
    entry["summary"].update(text=STORED, source="Wikipedia")
    entry["evaluation"]["status"] = "accepted"
    wd = entry["wikidata"]
    wd.update(qid="Q2848226", status="available", birth_year=1920, death_year=1989)
    for side, prop, year, raw in (
        ("birth", "P569", 1919, "+1919-05-23T00:00:00Z"),
        ("death", "P570", 1989, "+1989-10-21T00:00:00Z"),
    ):
        wd[side + "_time"] = {
            "status": "available", "property": prop, "raw_time": raw, "year": year,
            "precision": 11, "precision_kind": "day", "rank": "preferred",
            "calendar_model": "http://www.wikidata.org/entity/Q1985727",
        }
    return entry


def live(text):
    return {"title": "André Malet (philosopher)", "qid": "Q2848226", "pageid": 123,
            "summary": text, "identity_verified": True, "fetched_at": "2026-12-08T00:00:00Z"}


@pytest.mark.parametrize("summary,classification,readiness", [
    ("André Malet (1919–1989) was a French philosopher.", "changed and now says 1919", "READY_TO_REFRESH_AND_CORRECT"),
    ("André Malet (1920–1989) was a French philosopher.", "changed but still says 1920", "READY_TO_CORRECT_BUT_SUMMARY_STALE"),
    ("André Malet was born in 1920 and became a philosopher.", "changed but still says 1920", "READY_TO_CORRECT_BUT_SUMMARY_STALE"),
    ("André Malet was a French philosopher.", "no explicit life years", "READY_TO_REFRESH_AND_CORRECT"),
    (STORED, "unchanged", "READY_TO_CORRECT_BUT_SUMMARY_STALE"),
])
def test_summary_decisions_are_pure(summary, classification, readiness):
    entry = record()
    before = deepcopy(entry)
    report = build_investigation(entry, live(summary))
    assert report["comparison"]["classification"] == classification
    assert report["readiness"] == readiness
    assert report["hypothetical_presentation"]["heading"] == "<b>André Malet (1919–1989)</b>"
    assert entry == before
    assert report == build_investigation(entry, live(summary))


def test_identity_failure_holds_and_no_outbox_changes():
    entry = record()
    before = deepcopy(entry)
    report = build_investigation(entry, fetch_error="QID mismatch")
    assert report["readiness"] == "HOLD_IDENTITY_OR_SOURCE_CONFLICT"
    assert report["posting_state"]["frozen_normal_post_attempts"] == 0
    assert entry == before


def test_target_preconditions_fail_closed():
    entry = record()
    assert find_target({entry["title"]: entry}) is entry
    duplicate = deepcopy(entry)
    duplicate["title"] = "Other"
    with pytest.raises(ValueError, match="exactly one"):
        find_target({entry["title"]: entry, "Other": duplicate})
    entry["wikidata"]["birth_year"] = 1919
    with pytest.raises(ValueError, match="legacy years"):
        find_target({entry["title"]: entry})


def test_source_fetch_verifies_both_qid_and_rest_page_id():
    entry = record()
    calls = []
    class Response:
        def __init__(self, value):
            self.value = value
        def json(self):
            return self.value
    def request(url, params=None):
        calls.append((url, params))
        value = ({"query": {"pages": [{"title": entry["title"], "pageid": 123,
                 "pageprops": {"wikibase_item": "Q2848226"}}]}} if params else
                 {"title": entry["title"], "pageid": 123, "extract": STORED})
        return type("Result", (), {"ok": True, "error_reason": None, "response": Response(value)})()
    result = fetch_current_summary(entry, request=request, now="fixed")
    assert result["identity_verified"] and result["pageid"] == 123
    assert result["fetched_at"] == "fixed"
    assert len(calls) == 2 and calls[0][1]["titles"] == entry["title"]
    def wrong_request(url, params=None):
        value = {"query": {"pages": [{"title": entry["title"], "pageid": 123,
                 "pageprops": {"wikibase_item": "Q999"}}]}}
        return type("Result", (), {"ok": True, "response": Response(value)})()
    with pytest.raises(ValueError, match="identity mismatch"):
        fetch_current_summary(entry, request=wrong_request)


def test_read_only_file_and_no_backup(tmp_path, monkeypatch):
    entry = record()
    data_file = tmp_path / "database.jsonl"
    data_file.write_bytes(serialize_database_entries([entry]))
    before = sha256(data_file.read_bytes()).hexdigest()
    # Pure dossier building never calls an HTTP client or persistence routine.
    monkeypatch.setattr("wiki_philosopher_bot.wikipedia_api.safe_request",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    loaded = json.loads(data_file.read_text())
    build_investigation(loaded, live(STORED))
    assert sha256(data_file.read_bytes()).hexdigest() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["database.jsonl"]
