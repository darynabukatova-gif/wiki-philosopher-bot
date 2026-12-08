from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from threading import Lock

import pytest
import requests

from wiki_philosopher_bot import cache
from wiki_philosopher_bot import reviewed_birth_year_correction as correction
from wiki_philosopher_bot.database_schema import (
    make_empty_database_entry, make_pending_posting_attempt,
    make_pending_recent_death_notification, serialize_database_entries,
)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    folder = tmp_path / "private"
    folder.mkdir()
    records = {}
    for title, qid, old, year, md, death in (
        ("Alan Montefiore", "Q28033742", 1930, 1926, "12-29", 2024),
        ("Michael Tye (philosopher)", "Q708836", 2000, 1950, "00-00", None),
        ("André Malet (philosopher)", "Q2848226", 1920, 1919, "05-23", 1989),
    ):
        entry = make_empty_database_entry(title)
        entry["evaluation"]["status"] = "accepted"
        entry["summary"]["text"] = "A philosopher."
        entry["wikidata"].update(qid=qid, status="available", birth_year=old, death_year=death)
        entry["wikidata"]["birth_time"] = {
            "status": "available", "property": "P569", "rank": "preferred",
            "raw_time": "+{}-{}T00:00:00Z".format(year, md), "year": year,
            "precision": 9 if md == "00-00" else 11,
            "precision_kind": "year" if md == "00-00" else "day",
            "calendar_model": "http://www.wikidata.org/entity/Q1985727",
        }
        if qid == "Q2848226":
            entry["summary"]["text"] = "André Malet (1920–1989) was a philosopher."
            entry["wikidata"]["death_time"] = dict(entry["wikidata"]["birth_time"],
                property="P570", year=1989, raw_time="+1989-10-21T00:00:00Z")
        records[title] = entry
    state = {"root": str(folder), "branch": "main", "head": "a", "origin_main": "a",
             "status": "?? reports/", "behind_origin_main": 0}
    monkeypatch.setattr(correction, "repository_snapshot", lambda folder: dict(state))
    monkeypatch.setattr(correction, "_git", lambda *args: "database.jsonl")
    def forbidden(*args, **kwargs):
        raise AssertionError("No API/Telegram request allowed")
    monkeypatch.setattr(requests.sessions.Session, "request", forbidden)
    return records, folder, tmp_path / "backups", state


def run(setup, **kwargs):
    records, folder, backups, _ = setup
    original = serialize_database_entries(list(records.values()))
    (folder / "database.jsonl").write_bytes(original)
    result = correction.apply_reviewed_birth_years(
        folder, backups, sha256(original).hexdigest(), Lock(),
        _expected_counts=(3, 3), **kwargs,
    )
    return result, original


@pytest.mark.parametrize("problem", [
    "old_value", "missing", "duplicate", "rejected", "posted",
    "pending", "failed", "unknown", "summary", "evidence", "behind", "dirty",
])
def test_preconditions_fail_without_backup_or_partial_write(setup, problem):
    records, folder, backups, state = setup
    entry = records["Michael Tye (philosopher)"]
    if problem == "old_value":
        entry["wikidata"]["birth_year"] = 1950
    elif problem == "missing":
        entry["wikidata"]["qid"] = "Q999"
    elif problem == "duplicate":
        records["Alan Montefiore"]["wikidata"]["qid"] = "Q708836"
    elif problem == "rejected":
        entry["evaluation"]["status"] = "rejected"
    elif problem == "posted":
        entry["posting"].update(has_been_posted=True, legacy_posted_without_timestamp=True)
    elif problem in {"pending", "failed", "unknown"}:
        attempt = make_pending_posting_attempt(entry["title"], None, "Frozen")
        attempt["state"] = problem
        if problem != "pending":
            attempt["error_kind"] = "transport_ambiguous"
        entry["posting"]["attempts"] = [attempt]
    elif problem == "summary":
        entry["summary"]["text"] = "Michael Tye (2000–2020) was a philosopher."
        entry["wikidata"]["death_year"] = 2020
    elif problem == "evidence":
        entry["wikidata"]["birth_time"] = None
    elif problem == "behind":
        state["behind_origin_main"] = 2
    else:
        state["status"] = " M database.jsonl"
    result, original = run(setup)
    assert not result["ok"] and not result["persistence_succeeded"]
    assert result["backup"] is None
    assert not backups.exists()
    assert (folder / "database.jsonl").read_bytes() == original


@pytest.mark.parametrize("changes", [
    correction.APPROVED + (("Q2848226", 1920, 1919),),
    (("Q28033742", 1930, 1927), ("Q708836", 2000, 1950)),
    (("Q28033742", 1930, 1926),),
])
def test_exact_pair_only(setup, changes):
    result, original = run(setup, corrections=changes)
    assert not result["ok"] and "exact approved pair" in result["error"]
    assert not setup[2].exists()
    assert (setup[1] / "database.jsonl").read_bytes() == original


def test_one_verified_backup_before_atomic_write_and_two_field_diff(setup, monkeypatch):
    records, folder, backups, _ = setup
    # Non-target frozen state must be preserved too.
    protected = records["André Malet (philosopher)"]
    attempt = make_pending_posting_attempt(protected["title"], None, "Frozen legacy date text")
    attempt.update(state="cancelled", resolution_note="Not sent")
    protected["posting"]["attempts"] = [attempt]
    notification = make_pending_recent_death_notification(
        protected["title"], "Q2848226", "1989-10-21", "Frozen recent-death text")
    notification.update(state="cancelled", resolution_note="Not sent")
    protected["recent_death_notifications"] = [notification]
    before = deepcopy(records)
    writer = cache._rewrite_database_unlocked
    calls = []
    def wrapped_writer(candidate, name, data_folder):
        snapshots = list(backups.glob("*.jsonl"))
        assert len(snapshots) == 1
        assert snapshots[0].read_bytes() == (folder / "database.jsonl").read_bytes()
        calls.append("write")
        return writer(candidate, name, data_folder)
    monkeypatch.setattr(cache, "_rewrite_database_unlocked", wrapped_writer)
    result, original = run(setup)
    assert result["ok"], result.get("error")
    assert calls == ["write"]
    assert records == before
    assert len(list(backups.glob("*.jsonl"))) == len(list(backups.glob("*.meta.json"))) == 1
    assert result["backup"]["sha256"] == sha256(original).hexdigest()
    after = cache.load_database("database.jsonl", folder)
    assert len(result["exact_field_diff"]) == 2
    assert after[protected["title"]] == protected
    for title in ("Alan Montefiore", "Michael Tye (philosopher)"):
        changed = deepcopy(after[title])
        changed["wikidata"]["birth_year"] = before[title]["wikidata"]["birth_year"]
        assert changed == before[title]
    assert result["posting_outbox_verification"]["all_frozen_messages_and_fingerprints_unchanged"]
    assert after[protected["title"]]["recent_death_notifications"] == [notification]
    assert result["quality_findings_before"]["quality"]["structured_year_disagrees_legacy_year"] == 3
    assert result["quality_findings_after"]["quality"]["structured_year_disagrees_legacy_year"] == 1
    # Rerun is refused before a second backup.
    result2 = correction.apply_reviewed_birth_years(
        folder, backups, result["canonical_sha_after"], Lock(), _expected_counts=(3, 3))
    assert not result2["ok"] and result2["backup"] is None
    assert len(list(backups.glob("*.jsonl"))) == 1


def test_wrong_reviewed_sha_fails_before_backup(setup):
    records, folder, backups, _ = setup
    original = serialize_database_entries(list(records.values()))
    (folder / "database.jsonl").write_bytes(original)
    result = correction.apply_reviewed_birth_years(
        folder, backups, "0" * 64, Lock(), _expected_counts=(3, 3))
    assert not result["ok"] and "SHA differs" in result["error"]
    assert not backups.exists()
    assert (folder / "database.jsonl").read_bytes() == original


def test_repository_race_fails_before_backup(setup, monkeypatch):
    state = setup[3]
    snapshots = [dict(state), dict(state, head="new-head")]
    monkeypatch.setattr(correction, "repository_snapshot", lambda folder: snapshots.pop(0))
    result, original = run(setup)
    assert not result["ok"] and "changed during preflight" in result["error"]
    assert not setup[2].exists()
    assert (setup[1] / "database.jsonl").read_bytes() == original


def test_structural_verifier_rejects_unrelated_edit(setup):
    before = setup[0]
    after = deepcopy(before)
    for entry in after.values():
        for qid, _, new in correction.APPROVED:
            if entry["wikidata"]["qid"] == qid:
                entry["wikidata"]["birth_year"] = new
    assert len(correction.verify_two_field_diff(before, after)) == 2
    after["André Malet (philosopher)"]["summary"]["text"] = "Unexpected edit"
    with pytest.raises(ValueError, match="outside the two approved"):
        correction.verify_two_field_diff(before, after)


@pytest.mark.parametrize("failure", ["backup", "temporary_write", "atomic_replace"])
def test_persistence_failures_keep_original_canonical(setup, monkeypatch, failure):
    _, folder, backups, _ = setup
    if failure == "backup":
        monkeypatch.setattr(cache, "create_database_backup",
                            lambda *a, **k: cache.DatabaseBackupResult(error_reason="test failure"))
    elif failure == "temporary_write":
        original_temp = cache.tempfile.NamedTemporaryFile
        def fail_temp(*args, **kwargs):
            if kwargs.get("prefix") == ".database-rewrite-":
                raise OSError("test temp failure")
            return original_temp(*args, **kwargs)
        monkeypatch.setattr(cache.tempfile, "NamedTemporaryFile", fail_temp)
    else:
        original_replace = cache.os.replace
        def fail_replace(source, dest):
            if Path(dest) == folder / "database.jsonl":
                raise OSError("test replace failure")
            return original_replace(source, dest)
        monkeypatch.setattr(cache.os, "replace", fail_replace)
    result, original = run(setup)
    assert not result["ok"]
    assert (folder / "database.jsonl").read_bytes() == original
    assert not result["manual_reconciliation_required"]
    assert len(list(backups.glob("*.jsonl"))) == (0 if failure == "backup" else 1)


def test_repository_snapshot_uses_only_read_commands(monkeypatch, tmp_path):
    seen = []
    outputs = ["main", "a", "b", "?? reports/\n", "2", str(tmp_path)]
    def fake_run(command, **kwargs):
        seen.append(command[3:])
        return type("Result", (), {"stdout": outputs.pop(0)})()
    monkeypatch.setattr(correction.subprocess, "run", fake_run)
    state = correction.repository_snapshot(tmp_path)
    with pytest.raises(ValueError, match="commits absent locally"):
        correction.validate_repository(tmp_path, state)
    assert all(c[0] in {"branch", "rev-parse", "status", "rev-list"} for c in seen)
