from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from threading import Lock

import pytest
import requests

from wiki_philosopher_bot import cache
from wiki_philosopher_bot import andre_malet_correction as correction
from wiki_philosopher_bot.data_quality_reporting import build_data_quality_report
from wiki_philosopher_bot.database_schema import (
    make_empty_database_entry, make_pending_posting_attempt,
    make_pending_recent_death_notification,
    serialize_database_entries,
)
from wiki_philosopher_bot.life_date_presentation import format_life_dates_coarse_disambiguated
from wiki_philosopher_bot.posting_outbox import prepare_posting_attempt, dispatch_posting_attempt
from wiki_philosopher_bot.telegram_bot import TelegramResult, TELEGRAM_OUTCOME_CONFIRMED_SUCCESS
from wiki_philosopher_bot.utils import (
    has_unresolved_summary_life_date_conflict, is_posting_candidate,
)


def entry():
    item = make_empty_database_entry("André Malet (philosopher)")
    item["display_title"] = "André Malet"
    item["evaluation"]["status"] = "accepted"
    item["summary"].update(source="Wikipedia",
        text="André Malet (1920-1989) was a French philosopher.")
    wd = item["wikidata"]
    wd.update(qid="Q2848226", status="available", birth_year=1920, death_year=1989)
    for side, prop, year, raw in (
        ("birth", "P569", 1919, "+1919-05-23T00:00:00Z"),
        ("death", "P570", 1989, "+1989-10-21T00:00:00Z"),
    ):
        wd[side + "_time"] = {
            "status": "available", "property": prop, "year": year, "raw_time": raw,
            "precision": 11, "precision_kind": "day", "rank": "preferred",
            "calendar_model": "http://www.wikidata.org/entity/Q1985727",
        }
    return item


@pytest.fixture
def setup(tmp_path, monkeypatch):
    folder = tmp_path / "private"
    folder.mkdir()
    database = {"André Malet (philosopher)": entry()}
    state = {"root": str(folder), "branch": "main", "head": "a", "origin_main": "a",
             "status": "?? reports/", "behind_origin_main": 0}
    monkeypatch.setattr(correction, "repository_snapshot", lambda _: dict(state))
    monkeypatch.setattr(correction, "validate_repository", lambda *a: None)
    monkeypatch.setattr(requests.sessions.Session, "request",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("No network/Telegram")))
    return database, folder, tmp_path / "backups", state


def run(setup, **kwargs):
    database, folder, backups, _ = setup
    original = serialize_database_entries(list(database.values()))
    (folder / "database.jsonl").write_bytes(original)
    result = correction.apply_andre_malet_correction(folder, backups,
        sha256(original).hexdigest(), Lock(), _expected_counts=(len(database), 1), **kwargs)
    return result, original


def test_candidate_conflict_and_no_explicit_range():
    item = entry()
    assert is_posting_candidate(item)
    item["wikidata"]["birth_year"] = 1919
    assert has_unresolved_summary_life_date_conflict(item)
    assert not is_posting_candidate(item)
    assert format_life_dates_coarse_disambiguated(item)["text"] == "(1919–1989)"
    quality = build_data_quality_report({item["title"]: item})
    assert quality["posting_readiness"]["unposted_but_not_currently_postable_by_reason"] == {"summary_life_date_conflict": 1}
    item["summary"]["text"] = "André Malet was a French philosopher."
    assert not has_unresolved_summary_life_date_conflict(item)
    assert is_posting_candidate(item)
    item["summary"]["text"] = "André Malet (1919–1989) was a French philosopher."
    assert is_posting_candidate(item)


def test_manual_prepare_reports_conflict_without_outbox_mutation(setup):
    item = setup[0]["André Malet (philosopher)"]
    item["wikidata"]["birth_year"] = 1919
    before = deepcopy(item)
    result = prepare_posting_attempt(
        setup[0], {}, Lock(), Lock(), str(setup[1]), "database.jsonl", 5,
        title=item["title"])
    assert not result.ok and result.error_kind == "summary_life_date_conflict"
    assert item == before


def test_frozen_pending_attempt_dispatches_stored_text_despite_new_conflict(setup, monkeypatch):
    database, folder, _, _ = setup
    item = database["André Malet (philosopher)"]
    item["wikidata"]["birth_year"] = 1919
    frozen_text = "<b>André Malet (1920–1989)</b>\n\nFrozen historical summary"
    attempt = make_pending_posting_attempt(item["title"], None, frozen_text,
                                           attempt_id="frozen-old-message")
    item["posting"]["attempts"] = [attempt]
    (folder / "database.jsonl").write_bytes(serialize_database_entries(list(database.values())))
    monkeypatch.setattr("wiki_philosopher_bot.posting_outbox.prepare_philosopher_message",
                        lambda *a, **k: pytest.fail("must not regenerate frozen text"))
    sent = []
    result = dispatch_posting_attempt(database, attempt["attempt_id"], Lock(),
        str(folder), "database.jsonl", send=lambda text: sent.append(text) or
        TelegramResult(True, {"ok": True}, None, TELEGRAM_OUTCOME_CONFIRMED_SUCCESS, 17))
    assert result.ok and sent == [frozen_text]


@pytest.mark.parametrize("problem", [
    "old_year", "qid", "duplicate", "rejected", "posted", "attempt",
    "evidence", "summary", "behind", "dirty",
])
def test_preconditions_fail_without_backup(setup, problem):
    database, folder, backups, state = setup
    item = database["André Malet (philosopher)"]
    if problem == "old_year":
        item["wikidata"]["birth_year"] = 1919
    elif problem == "qid":
        item["wikidata"]["qid"] = "Q999"
    elif problem == "duplicate":
        other = deepcopy(item)
        other["title"] = "Other"
        database["Other"] = other
    elif problem == "rejected":
        item["evaluation"]["status"] = "rejected"
    elif problem == "posted":
        item["posting"].update(has_been_posted=True, legacy_posted_without_timestamp=True)
    elif problem == "attempt":
        item["posting"]["attempts"] = [make_pending_posting_attempt(item["title"], None, "Frozen")]
    elif problem == "evidence":
        item["wikidata"]["birth_time"]["year"] = 1920
    elif problem == "summary":
        item["summary"]["text"] = "André Malet was a French philosopher."
    elif problem == "behind":
        state["behind_origin_main"] = 1
        monkey = __import__("pytest").MonkeyPatch()
        monkey.setattr(correction, "validate_repository", lambda *a: (_ for _ in ()).throw(ValueError("behind")))
    else:
        state["status"] = " M database.jsonl"
        monkey = __import__("pytest").MonkeyPatch()
        monkey.setattr(correction, "validate_repository", lambda *a: (_ for _ in ()).throw(ValueError("dirty")))
    result, original = run(setup)
    assert not result["ok"] and result["backup"] is None
    assert not backups.exists()
    assert (folder / "database.jsonl").read_bytes() == original
    if problem in ("behind", "dirty"):
        monkey.undo()


def test_one_verified_backup_atomic_one_field_write(setup, monkeypatch):
    database, folder, backups, _ = setup
    notification = make_pending_recent_death_notification(
        "André Malet (philosopher)", "Q2848226", "1989-10-21", "Frozen death message")
    notification.update(state="cancelled", resolution_note="No dispatch")
    database["André Malet (philosopher)"]["recent_death_notifications"] = [notification]
    before = deepcopy(database)
    original_writer = cache._rewrite_database_unlocked
    called = []
    def writer(candidate, filename, data_folder):
        copies = list(backups.glob("*.jsonl"))
        assert len(copies) == 1 and copies[0].read_bytes() == (folder / "database.jsonl").read_bytes()
        called.append(True)
        return original_writer(candidate, filename, data_folder)
    monkeypatch.setattr(cache, "_rewrite_database_unlocked", writer)
    result, original = run(setup)
    assert result["ok"], result.get("error")
    assert called == [True] and result["backup"]["sha256"] == sha256(original).hexdigest()
    after = cache.load_database("database.jsonl", str(folder))
    assert result["exact_field_diff"]["field"] == "wikidata.birth_year"
    assert after["André Malet (philosopher)"]["wikidata"]["birth_year"] == 1919
    expected = deepcopy(before)
    expected["André Malet (philosopher)"]["wikidata"]["birth_year"] = 1919
    assert after == expected
    assert after["André Malet (philosopher)"]["recent_death_notifications"] == [notification]
    assert result["quality_before"]["structured_year_disagrees_legacy_year"] == 1
    assert result["quality_after"]["structured_year_disagrees_legacy_year"] == 0
    assert result["quality_after"]["summary_life_date_conflict"] == 1
    assert database == before
    again = correction.apply_andre_malet_correction(folder, backups,
        result["canonical_sha_after"], Lock(), _expected_counts=(1, 1))
    assert not again["ok"] and again["backup"] is None


def test_atomic_replace_failure_preserves_canonical(setup, monkeypatch):
    folder = setup[1]
    original_replace = cache.os.replace
    def fail(source, destination):
        if Path(destination) == folder / "database.jsonl":
            raise OSError("atomic replace failed")
        return original_replace(source, destination)
    monkeypatch.setattr(cache.os, "replace", fail)
    result, original = run(setup)
    assert not result["ok"] and not result["manual_reconciliation_required"]
    assert (folder / "database.jsonl").read_bytes() == original
