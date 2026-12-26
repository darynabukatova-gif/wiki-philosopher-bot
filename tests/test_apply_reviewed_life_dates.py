from copy import deepcopy
from hashlib import sha256

import pytest

from wiki_philosopher_bot import cache
from wiki_philosopher_bot.cli import apply_reviewed_life_dates as command
from wiki_philosopher_bot.database_schema import make_empty_database_entry, serialize_database_entries


@pytest.fixture
def snapshot(tmp_path):
    entries = []
    for qid, fields in command.SCOPE.items():
        e = make_empty_database_entry(qid)
        e["evaluation"]["status"] = "accepted"
        wd = e["wikidata"]
        wd.update(qid=qid, status="available")
        for field, (before, _) in fields.items():
            wd[field] = before
        raw, precision, rank = command.EXPECTED[qid]
        side = "death" if qid == "Q2372894" else "birth"
        wd[side + "_time"] = {
            "status": "available", "property": "P570" if side == "death" else "P569",
            "raw_time": raw, "precision": precision, "rank": rank, "year": int(raw[1:5]),
            "precision_kind": "day" if precision == 11 else "year",
            "calendar_model": "http://www.wikidata.org/entity/Q1985727",
        }
        entries.append(e)
    folder = tmp_path / "data"
    folder.mkdir()
    path = folder / "database.jsonl"
    raw = serialize_database_entries(entries)
    path.write_bytes(raw)
    backups = tmp_path / "backups"
    backups.mkdir()
    return folder, backups, raw


def test_dry_apply_idempotent(snapshot):
    folder, backups, raw = snapshot
    digest = sha256(raw).hexdigest()
    dry = command.run(folder, digest)
    assert dry["outcome"] == "dry_run" and not list(backups.iterdir())
    assert (folder / "database.jsonl").read_bytes() == raw
    applied = command.run(folder, digest, apply=True, backup_folder=backups)
    assert applied["outcome"] == "applied"
    assert len(applied["changes"]) == 11
    again = command.run(folder, applied["sha_after"], apply=True, backup_folder=backups)
    assert again["outcome"] == "already_applied" and again["backup"] is None


def test_missing_verification_provenance_rejected(snapshot):
    folder, _, raw = snapshot
    database = cache.load_database("database.jsonl", str(folder))
    with pytest.raises(ValueError):
        command.plan(database, "unknown")
    candidate, _ = command.plan(database, "2026-12-26T00:00:00Z")
    entry = next(iter(candidate.values()))
    decision = next(iter(entry["wikidata"][command.KEY].values()))
    del decision["verification"]
    with pytest.raises(ValueError):
        command.plan(candidate, "2026-12-26T00:00:00Z")


@pytest.mark.parametrize("problem", ["stale", "duplicate", "metadata", "evidence"])
def test_preconditions(snapshot, problem):
    folder, backups, raw = snapshot
    db = cache.load_database("database.jsonl", str(folder))
    e = next(iter(db.values()))
    if problem == "stale":
        e["wikidata"]["birth_year"] = 1234
    elif problem == "duplicate":
        other = deepcopy(e)
        other["title"] = "duplicate"
        db["duplicate"] = other
    elif problem == "metadata":
        e["wikidata"][command.KEY] = {}
    else:
        e["wikidata"]["birth_time"]["rank"] = "normal"
    with pytest.raises(ValueError):
        command.plan(db, "2026-12-26T00:00:00Z")
    assert not list(backups.iterdir())


@pytest.mark.parametrize("failure", ["backup", "write", "race", "hash"])
def test_failure_safety(snapshot, monkeypatch, failure):
    folder, backups, raw = snapshot
    if failure == "backup":
        monkeypatch.setattr(cache, "create_database_backup", lambda *a, **k: cache.DatabaseBackupResult())
    elif failure == "write":
        monkeypatch.setattr(cache, "_rewrite_database_unlocked", lambda *a: (_ for _ in ()).throw(OSError("write failed")))
    elif failure == "race":
        original = command.plan
        def race(*args):
            result = original(*args)
            (folder / "database.jsonl").write_bytes(raw + b"\n")
            return result
        monkeypatch.setattr(command, "plan", race)
    with pytest.raises((ValueError, OSError)):
        command.run(folder, "bad" if failure == "hash" else sha256(raw).hexdigest(),
                    apply=True, backup_folder=backups)
    assert (folder / "database.jsonl").read_bytes() == (raw + b"\n" if failure == "race" else raw)
