import json
from copy import deepcopy
from hashlib import sha256

import pytest

from wiki_philosopher_bot.reviewed_display_application import PLAN, apply_reviewed_display_metadata


def _record(qid, title, birth=2000, death=2050):
    return {"schema_version": 1, "title": title, "display_title": title,
        "summary": {"fetched_at": None, "source": "Wikipedia", "text": ""},
        "quotes": {"failure": None, "fetched_at": None, "items": [], "parser_version": None, "status": "unknown"},
        "posting": {"has_been_posted": False, "legacy_posted_without_timestamp": False, "posted_at": []},
        "migration": {"conflicts": [], "legacy_sources": []},
        "evaluation": {"status": "accepted", "algorithm_version": 2, "philosopher_confidence": 1,
            "human_confidence": 1, "content_confidence": 1, "reasons": [], "processed_at": 0,
            "legacy_result": None},
        "wikidata": {"status": "available", "reason": None, "instances": [], "occupations": [],
            "is_human": True, "is_philosopher": True, "fetched_at": 0, "qid": qid,
        "qid": qid, "birth_year": birth, "death_year": death,
        "birth_time": {"status": "available", "property": "P569", "year": birth,
                        "precision_kind": "year", "raw_time": "+2000-00-00T00:00:00Z", "precision": 9,
                        "rank": "normal", "calendar_model": "http://www.wikidata.org/entity/Q1985727"},
        "death_time": {"status": "available", "property": "P570", "year": death,
                        "precision_kind": "year", "raw_time": "{}{:04d}-00-00T00:00:00Z".format("-" if death < 0 else "+", abs(death)), "precision": 9,
                        "rank": "normal", "calendar_model": "http://www.wikidata.org/entity/Q1985727"},
    }}


def _database(tmp_path):
    # A compact fixture uses the real plan but substitutes source guards for all
    # target records; this keeps the test independent of the private database.
    entries = {}
    for i, (qid, plan) in enumerate(PLAN.items()):
        expected = plan["expected"]
        entry = _record(qid, "Target {}".format(i), expected["birth_year"], expected["death_year"])
        for side in ("birth", "death"):
            key = side + "_evidence"
            if key in expected:
                raw, precision, rank, calendar = expected[key]
                kinds = {6: "millennium", 7: "century", 9: "year", 11: "day"}
                entry["wikidata"][side + "_time"].update(raw_time=raw, precision=precision,
                    year=int(raw[:5]) if raw[:1] in "+-" else int(raw[:4]), precision_kind=kinds.get(precision, "year"),
                    rank=rank, calendar_model=calendar)
        entries[entry["title"]] = entry
    path = tmp_path / "database.jsonl"
    path.write_text("".join(json.dumps(v, sort_keys=True) + "\n" for v in entries.values()))
    return tmp_path, entries


def test_display_metadata_dry_run_is_additive_and_hash_stable(tmp_path):
    folder, _ = _database(tmp_path)
    path = folder / "database.jsonl"
    before = sha256(path.read_bytes()).hexdigest()
    result = apply_reviewed_display_metadata(folder, before)
    assert result["ok"] and result["outcome"] == "dry_run"
    assert result["canonical_sha_after"] == before
    assert not result["persistence_succeeded"]
    assert path.read_bytes()  # no rewrite required
    assert sha256(path.read_bytes()).hexdigest() == before


def test_display_metadata_apply_and_idempotence(tmp_path):
    folder, _ = _database(tmp_path)
    path = folder / "database.jsonl"
    before = sha256(path.read_bytes()).hexdigest()
    backup = tmp_path.parent / (tmp_path.name + "-backup")
    backup.mkdir()
    result = apply_reviewed_display_metadata(folder, before, apply=True, backup_folder=backup)
    assert result["ok"] and result["persistence_succeeded"]
    assert result["backup"]["sha256"] == before
    after = sha256(path.read_bytes()).hexdigest()
    second = apply_reviewed_display_metadata(folder, after)
    assert second["already_applied"] and second["outcome"] == "already_applied"


def test_display_metadata_rejects_stale_hash_without_backup(tmp_path):
    folder, _ = _database(tmp_path)
    with pytest.raises(ValueError, match="hash"):
        apply_reviewed_display_metadata(folder, "0" * 64, apply=True, backup_folder=tmp_path / "backup")
    assert not (tmp_path / "backup").exists()
