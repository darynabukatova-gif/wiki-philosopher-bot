from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from threading import Lock

import pytest

from wiki_philosopher_bot import cache
from wiki_philosopher_bot.database_schema import make_empty_database_entry, serialize_database_entries
from wiki_philosopher_bot.reviewed_life_dates import merge_observation
from wiki_philosopher_bot import reviewed_memorial_metadata as reviewed
from wiki_philosopher_bot.utils import has_usable_posting_summary

NOW = datetime(2026, 12, 29, 1, tzinfo=timezone.utc)


@pytest.fixture
def case(tmp_path):
    entry = make_empty_database_entry(reviewed.TITLE)
    entry["evaluation"]["status"] = "accepted"
    entry["summary"]["text"] = reviewed.OLD_BIOGRAPHY
    entry["wikidata"].update(status="available", qid=reviewed.QID, birth_year=1932,
                             birth_date="1932-11-15", death_year=2026, death_date=reviewed.DEATH)
    unrelated = make_empty_database_entry("Another philosopher")
    directory = tmp_path / "data"
    directory.mkdir()
    raw = serialize_database_entries([entry, unrelated])
    (directory / "database.jsonl").write_bytes(raw)
    observation = dict(retrieved_at="2026-12-29T00:00:00+00:00",
                       reviewed_at="2026-12-29T00:02:00+00:00",
                       entity=dict(id=reviewed.QID, title=reviewed.TITLE, label=reviewed.TITLE,
                                   claims={"P570": [dict(id=reviewed.QID+"$fixture", rank="normal",
                                      mainsnak=dict(property="P570", snaktype="value", datatype="time",
                                        datavalue=dict(type="time", value=dict(
                                            time="+2026-12-22T00:00:00Z", precision=11,
                                            calendarmodel=reviewed.GREGORIAN, before=0, after=0, timezone=0))))]}))
    return directory, raw, observation


def run(case, **kwargs):
    folder, raw, observation = case
    options = dict(expected_qid=reviewed.QID, now=NOW)
    options.update(kwargs)
    digest = options.pop("digest", sha256(raw).hexdigest())
    return reviewed.apply_reviewed_memorial(folder, digest, observation, **options)


def test_dry_run_apply_and_idempotence(case, tmp_path):
    folder, raw, _ = case
    path = folder / "database.jsonl"
    dry = run(case)
    assert dry["outcome"] == "dry_run" and path.read_bytes() == raw
    assert not dry["before"]["memorial_eligibility"]["eligible"]
    assert dry["after"]["memorial_eligibility"]["eligible"]
    assert dry["before"]["normal_heading"] == dry["after"]["normal_heading"]
    backups = tmp_path / "backups"
    applied = run(case, apply=True, backup_folder=backups)
    assert Path(applied["backup"]["path"]).read_bytes() == raw
    final = path.read_bytes()
    again = run(case, apply=True, backup_folder=backups, digest=applied["canonical_sha_after"])
    assert again["outcome"] == "already_applied" and again["backup"] is None
    assert path.read_bytes() == final
    assert b'"title":"Another philosopher"' in final
    assert [l for l in final.splitlines() if b'"title":"Another philosopher"' in l] == [
        l for l in raw.splitlines() if b'"title":"Another philosopher"' in l]


@pytest.mark.parametrize("scenario", ["sha", "qid", "competing", "timestamp"])
def test_rejects_bad_preconditions(case, tmp_path, scenario):
    folder, raw, observation = case
    kwargs = dict(apply=True, backup_folder=tmp_path / "backups")
    if scenario == "sha":
        kwargs["digest"] = "0"*64
    elif scenario == "qid":
        kwargs["expected_qid"] = "Q1"
    elif scenario == "competing":
        claims = observation["entity"]["claims"]["P570"]
        claim = deepcopy(claims[0])
        claim["mainsnak"]["datavalue"]["value"]["time"] = "+2026-12-23T00:00:00Z"
        claims.append(claim)
    else:
        observation["reviewed_at"] = "bad date"
    with pytest.raises(ValueError):
        run(case, **kwargs)
    assert (folder / "database.jsonl").read_bytes() == raw
    assert not kwargs["backup_folder"].exists()


def test_atomic_replace_failure_preserves_backup_and_original(case, tmp_path, monkeypatch):
    folder, raw, _ = case
    original = cache.os.replace

    def replace(src, dst):
        if Path(dst) == folder / "database.jsonl":
            raise OSError("fixture: cannot replace database")
        return original(src, dst)

    monkeypatch.setattr(cache.os, "replace", replace)
    backups = tmp_path / "backups"
    with pytest.raises(OSError, match="cannot replace"):
        run(case, apply=True, backup_folder=backups)
    assert (folder / "database.jsonl").read_bytes() == raw
    assert list(backups.glob("*.jsonl"))[0].read_bytes() == raw
    assert not list(folder.glob(".database-rewrite-*"))


def test_conflicting_refresh_preserves_review_and_biography(case, tmp_path):
    run(case, apply=True, backup_folder=tmp_path / "backups")
    folder, _, _ = case
    database = cache.load_database("database.jsonl", str(folder))
    original = deepcopy(database[reviewed.TITLE])
    assert has_usable_posting_summary(original)
    wd = original["wikidata"]
    changed = {"death_date":"2026-12-23", "death_year":2026,
               "death_time":dict(wd["death_time"], raw_time="+2026-12-23T00:00:00Z")}
    assert merge_observation(wd, changed, ("death_date", "death_year")) == wd

    def refresh(entry):
        entry["wikidata"].update(changed)
        entry["summary"] = dict(text=reviewed.OLD_BIOGRAPHY, source="Wikipedia", fetched_at=1)

    cache.update_database_entry(database, reviewed.TITLE, refresh, "database.jsonl",
                                str(folder), Lock())
    assert database[reviewed.TITLE] == original


def test_schema_rejects_malformed_review_provenance(case):
    from wiki_philosopher_bot.database_schema import validate_database_entry

    folder, _, observation = case
    records = cache.load_database("database.jsonl", str(folder))
    _, proposed = reviewed.build_proposal(records, observation, expected_qid=reviewed.QID, now=NOW)
    proposed["summary"]["review"]["source_urls"] = ["not a URL"]
    proposed["wikidata"]["reviewed_life_dates"]["death_date"]["source_observation"]["statement"]["id"] = "Q1$wrong"
    errors = validate_database_entry(proposed)
    assert any("summary.review" in error for error in errors)
    assert any("statement provenance" in error for error in errors)
