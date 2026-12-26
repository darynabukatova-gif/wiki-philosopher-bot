from copy import deepcopy
from datetime import date
from threading import Lock

import pytest

from wiki_philosopher_bot import cache, evaluation
from wiki_philosopher_bot.cli import check_recent_deaths, refresh_wikidata_dates, refresh_wikidata_life_evidence
from wiki_philosopher_bot.cli.preview_reviewed_life_dates import _entity
from wiki_philosopher_bot.data_quality_reporting import quality_findings_for_accepted_entries
from wiki_philosopher_bot.database_schema import (
    make_empty_database_entry, make_pending_posting_attempt, serialize_database_entries, validate_database_entry,
)
from wiki_philosopher_bot.death_reporting import build_historical_death_report
from wiki_philosopher_bot.life_date_presentation import format_life_dates_coarse_disambiguated
from wiki_philosopher_bot.reviewed_life_dates import KEY, preserve_reviews, reviewed_disagreements
from wiki_philosopher_bot.utils import is_posting_candidate
from wiki_philosopher_bot.wikipedia_api import BatchLookupResult, get_life_date_evidence_from_wikidata


TITLE = "Example Philosopher"


def fixture_entry():
    entry = make_empty_database_entry(TITLE)
    entry["evaluation"]["status"] = "accepted"
    entry["summary"]["text"] = TITLE + " was a philosopher."
    entry["wikidata"].update(status="available", qid="Q123", birth_year=1637, death_year=1706)
    for field, previous in (("death_year", 1715), ("death_date", "1715-06-09")):
        entry["wikidata"].setdefault(KEY, {})[field] = {
            "value": entry["wikidata"][field], "previous_value": previous,
            "reason": "Independent authority", "source_urls": ["https://example.org/authority"],
            "reviewed_at": "2026-12-26T00:00:00Z", "observed_evidence": None,
        }
    return entry


def save(tmp_path, entry):
    (tmp_path / "database.jsonl").write_bytes(serialize_database_entries([entry]))
    return {TITLE: entry}


def test_schema_and_reconstruction():
    assert not validate_database_entry(make_empty_database_entry(TITLE))
    entry = fixture_entry()
    assert not validate_database_entry(entry)
    wd = entry["wikidata"]
    with pytest.raises(ValueError, match="identity"):
        preserve_reviews(wd, {**wd, "qid": "Q456"})
    del wd[KEY]["death_date"]["value"]
    assert validate_database_entry(entry)


def test_display_override_is_optional_and_validated_separately():
    entry = make_empty_database_entry(TITLE)
    entry["evaluation"]["status"] = "accepted"
    entry["wikidata"].update(status="available", qid="Q123", birth_year=205, death_year=212)
    entry["wikidata"]["reviewed_life_date_display"] = {
        "birth": {"action": "suppress", "qid": "Q123", "reason": "activity period",
                   "source_urls": ["https://example.org/review"],
                   "reviewed_at": "2026-12-26T00:00:00Z"},
        "death": {"action": "suppress", "qid": "Q123", "reason": "activity period",
                   "source_urls": ["https://example.org/review"],
                   "reviewed_at": "2026-12-26T00:00:00Z"},
    }
    assert not validate_database_entry(entry)
    del entry["wikidata"]["reviewed_life_date_display"]["death"]
    assert not validate_database_entry(entry)


def test_display_override_survives_reconstruction_without_scalar_reviews():
    entry = make_empty_database_entry(TITLE)
    entry["wikidata"].update(qid="Q123", birth_year=205)
    entry["wikidata"]["reviewed_life_date_display"] = {
        "birth": {"action": "suppress", "qid": "Q123", "reason": "activity period",
                   "source_urls": ["https://example.org/review"],
                   "reviewed_at": "2026-12-26T00:00:00Z"}
    }
    candidate = {"qid": "Q123", "birth_year": 205, "birth_time": None}
    preserved = preserve_reviews(entry["wikidata"], candidate)
    assert preserved["reviewed_life_date_display"] == entry["wikidata"]["reviewed_life_date_display"]


@pytest.mark.parametrize("module,runner", [
    (refresh_wikidata_dates, refresh_wikidata_dates.run_apply),
    (refresh_wikidata_dates, lambda db, titles, folder: refresh_wikidata_dates.run_exact_date_enrichment(
        db, titles, folder, apply=True)),
    (check_recent_deaths, check_recent_deaths.run_apply),
])
def test_persisted_refreshes_protect_null_and_frozen_outbox(tmp_path, monkeypatch, module, runner):
    entry = fixture_entry()
    entry["posting"]["attempts"] = [make_pending_posting_attempt(TITLE, None, "Frozen payload")]
    wd = entry["wikidata"]
    replay = _entity({**wd, "birth_date": "1637-12-12"}, wd[KEY])
    monkeypatch.setattr(module, "get_wikidata_entities_batch", lambda *a, **k: BatchLookupResult({"Q123": replay}, None))
    saved = deepcopy(entry)
    result = runner(save(tmp_path, entry), [TITLE], str(tmp_path))
    assert result["operational_failures"] == 0
    reread = cache.load_database("database.jsonl", str(tmp_path))[TITLE]
    actual = reread["wikidata"]
    assert actual["death_date"] is None and actual["death_year"] == 1706
    assert actual[KEY] == saved["wikidata"][KEY]
    assert actual["death_time"]["year"] == 1715
    assert reread["posting"] == saved["posting"]
    assert not reread.get("recent_death_notifications")
    assert {d["classification"] for d in reviewed_disagreements(actual)} == {"new_source_disagreement"}
    findings = quality_findings_for_accepted_entries([reread])
    assert findings["reviewed_life_date_source_disagreements"]["count"] == 2
    assert findings["structured_year_disagrees_legacy_year"]["count"] == 0
    if runner.__name__ == "<lambda>":
        assert actual["birth_date"] == "1637-12-12"


def test_evaluation_rebuild_returns_reviewed_values(tmp_path):
    entry = fixture_entry()
    wd = entry["wikidata"]
    replay = _entity(wd, wd[KEY])
    wd["status"] = "unknown"
    db = save(tmp_path, entry)
    prepared = evaluation.prepare_entity_cached(TITLE, db, {TITLE: "Q123"}, {"Q123": replay},
        {"prepared_entities": 0}, Lock(), Lock(), str(tmp_path))
    assert prepared["death"] == 1706 and prepared["death_date"] is None
    assert db[TITLE]["wikidata"][KEY] == wd[KEY]
    assert prepared["death_time"]["year"] == 1715


def test_structured_refresh_retains_changed_claim(tmp_path, monkeypatch):
    entry = fixture_entry()
    wd = entry["wikidata"]
    old_claim = _entity(wd, {})
    wd["death_time"] = get_life_date_evidence_from_wikidata(old_claim)["death_time"]
    replay = _entity(wd, wd[KEY])
    monkeypatch.setattr(refresh_wikidata_life_evidence, "get_wikidata_entities_batch",
                        lambda *a, **k: BatchLookupResult({"Q123": replay}, None))
    db = save(tmp_path, entry)
    proposals, results = refresh_wikidata_life_evidence.collect_proposals(db, [TITLE])
    refresh_wikidata_life_evidence.apply_proposals(db, proposals)
    assert db[TITLE]["wikidata"]["death_time"]["year"] == 1715
    assert db[TITLE]["wikidata"]["death_date"] is None
    assert results["record_entries"][0]["reviewed_source_disagreements"]


def test_display_summary_and_historical_count():
    entry = fixture_entry()
    entry["summary"]["text"] = TITLE + " (1637 – 9 June 1715) was a philosopher."
    assert format_life_dates_coarse_disambiguated(entry)["text"] == "(1637–1706)"
    assert not is_posting_candidate(entry)
    report = build_historical_death_report({TITLE: entry}, date(1706, 1, 1), date(1715, 12, 31),
                                          database_sha256="fixture")
    assert report["interval_results"]["exact_deaths"] == 0
    assert report["interval_results"]["year_only_potential_matches"] == 1
