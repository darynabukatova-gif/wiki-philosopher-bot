from copy import deepcopy
from hashlib import sha256
import json

import pytest

from wiki_philosopher_bot.cli.reviewed_birth_year_proposal import write_proposal
from wiki_philosopher_bot.database_schema import (
    make_empty_database_entry, make_pending_posting_attempt, serialize_database_entries,
)
from wiki_philosopher_bot.reviewed_birth_year_proposal import build_reviewed_proposal


def claim(prop, year, md="00-00"):
    day = md != "00-00"
    return {"property": prop, "status": "available", "rank": "normal",
            "year": year, "raw_time": "+{}-{}T00:00:00Z".format(year, md),
            "precision": 11 if day else 9, "precision_kind": "day" if day else "year",
            "calendar_model": "http://www.wikidata.org/entity/Q1985727"}


@pytest.fixture
def db():
    # Deliberately different titles: selection is by QID, never by title.
    records = {}
    for name, qid, old, birth, death in (
        ("A", "Q28033742", 1930, claim("P569", 1926, "12-29"), claim("P570", 2024)),
        ("B", "Q2848226", 1920, claim("P569", 1919, "05-23"), claim("P570", 1989, "10-21")),
        ("C", "Q708836", 2000, claim("P569", 1950), None),
    ):
        entry = make_empty_database_entry(name)
        entry["evaluation"]["status"] = "accepted"
        entry["summary"]["text"] = "B (1920–1989) was a philosopher." if name == "B" else "A philosopher."
        entry["wikidata"].update(qid=qid, status="available", birth_year=old, birth_time=birth,
                                 death_year=death["year"] if death else None, death_time=death)
        records[name] = entry
    return records


@pytest.mark.parametrize("problem", ["wrong_qid", "missing", "duplicate", "wrong_year", "rejected"])
def test_fails_closed_for_entire_proposal(db, problem, tmp_path):
    if problem == "missing":
        del db["C"]
    elif problem == "duplicate":
        db["Extra"] = deepcopy(db["C"])
        db["Extra"].update(title="Extra", display_title="Extra")
        db["Extra"]["evaluation"]["status"] = "rejected"
    elif problem == "wrong_qid":
        db["C"]["wikidata"]["qid"] = "Q123"
    elif problem == "wrong_year":
        db["C"]["wikidata"]["birth_year"] = 1950
    else:
        db["C"]["evaluation"]["status"] = "rejected"
    folder = tmp_path / "data"
    folder.mkdir()
    canonical = folder / "database.jsonl"
    original = serialize_database_entries(list(db.values()))
    canonical.write_bytes(original)
    with pytest.raises(ValueError, match="Q708836"):
        write_proposal(folder, tmp_path / "proposal.json")
    assert canonical.read_bytes() == original
    assert not (tmp_path / "proposal.json").exists()


def test_real_formatter_and_findings_on_copy_only(db):
    original = deepcopy(db)
    proposals = build_reviewed_proposal(db)["proposed_corrections"]
    assert db == original
    assert [(p["current_suffix"], p["proposed_suffix"], p["readiness"]) for p in proposals] == [
        ("(died 2024)", "(1926–2024)", "READY_TO_APPLY"),
        ("(died 1989)", "(1919–1989)", "HOLD_SUMMARY_CONFLICT"),
        ("", "(born 1950)", "READY_TO_APPLY"),
    ]
    for p in proposals:
        assert p["findings_before"] == ["structured_year_disagrees_legacy_year"]
        assert set(p["proposed_values"]) == {"wikidata.birth_year"}
        assert p["unchanged_values"]["birth_date"] is None
        assert p["unchanged_values"]["death_date"] is None
        assert not p["summary_check"]["summary_conflict_before"]
    assert proposals[1]["findings_after"] == ["summary_life_date_conflict"]
    assert proposals[1]["summary_check"]["summary_conflict_after_proposed_correction"]
    assert "1920–1989" in proposals[1]["summary_check"]["fragment"]
    assert proposals[0]["findings_after"] == proposals[2]["findings_after"] == []


def test_holds_other_local_inconsistencies(db):
    db["C"]["wikidata"]["birth_time"] = None
    db["A"]["wikidata"]["birth_date"] = "1930-04-01"
    a, _, c = build_reviewed_proposal(db)["proposed_corrections"]
    assert a["findings_after"] == ["exact_date_year_disagrees_stored_year"]
    assert a["readiness"] == c["readiness"] == "HOLD_OTHER_REASON"


def test_frozen_post_is_only_reported_not_regenerated(db):
    attempt = make_pending_posting_attempt("A", None, "Original frozen text")
    attempt.update(state="sent", telegram_message_id=42)
    db["A"]["posting"].update(has_been_posted=True, attempts=[attempt], posted_at=[1])
    original = deepcopy(db)
    state = build_reviewed_proposal(db)["proposed_corrections"][0]["posting_state"]
    assert state["already_posted"] and state["has_frozen_normal_post_attempt"]
    assert not state["unposted_candidate"]
    assert "not change" in state["historical_message_note"]
    assert db == original


def test_deterministic_json_and_database_unchanged(db, tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    canonical = folder / "database.jsonl"
    content = serialize_database_entries(list(db.values()))
    canonical.write_bytes(content)
    output = tmp_path / "report.json"
    result = write_proposal(folder, output)
    first = output.read_bytes()
    assert json.loads(first)["canonical_database_sha256"] == sha256(content).hexdigest()
    assert result["canonical_sha_after_dry_run"] == sha256(canonical.read_bytes()).hexdigest()
    write_proposal(folder, output)
    assert output.read_bytes() == first
    assert result["aggregate"]["by_readiness"] == {
        "READY_TO_APPLY": 2, "HOLD_SUMMARY_CONFLICT": 1, "HOLD_OTHER_REASON": 0}
    assert build_reviewed_proposal(db) == build_reviewed_proposal(dict(reversed(list(db.items()))))
    with pytest.raises(ValueError):
        write_proposal(folder, canonical)
    assert list(folder.iterdir()) == [canonical]
    assert canonical.read_bytes() == content
