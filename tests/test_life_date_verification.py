from copy import deepcopy
from types import SimpleNamespace

import pytest

from wiki_philosopher_bot import life_date_verification as audit
from wiki_philosopher_bot.cli import verify_life_dates as cli
from wiki_philosopher_bot.database_schema import make_empty_database_entry, serialize_database_entries
from wiki_philosopher_bot.wikipedia_api import BatchLookupResult, get_life_date_evidence_from_wikidata


def person(title, qid, birth, death, summary=None):
    entry = make_empty_database_entry(title)
    entry["evaluation"]["status"] = "accepted"
    entry["summary"]["text"] = summary or title + " was a philosopher."
    entry["wikidata"].update(status="available", qid=qid, birth_year=birth, death_year=death)
    return entry


def claim(year, rank):
    return {"rank": rank, "mainsnak": {"snaktype": "value", "datavalue": {"type": "time",
        "value": {"time": "+{:04d}-01-01T00:00:00Z".format(year), "precision": 9,
                  "calendarmodel": "http://www.wikidata.org/entity/Q1985727"}}},
        "references": [{"snaks": {"P854": [{"datavalue": {"value": "https://example.org/source"}}]}}],
        "qualifiers": {"P1480": [{"datavalue": {"value": {"id": "Q5727902"}}}]}}


def test_wikimedia_batches_keep_alternatives_and_verify_wikipedia_identity():
    targets = {"Q1": person("Example", "Q1", 1809, None),
               "Q2": person("Wrong person", "Q2", None, None)}
    entities = {
        "Q1": {"id": "Q1", "claims": {"P569": [claim(1809, "normal"), claim(1810, "preferred")]},
               "sitelinks": {"enwiki": {"title": "Example (writer)"}}},
        "Q2": {"id": "Q2", "claims": {}},
    }
    calls = []

    def fetch(ids, **options):
        calls.append(("entities", ids, options))
        return BatchLookupResult(entities, None)

    def request(url, params, **options):
        calls.append(("wiki", params, options))
        response = {"query": {"pages": [
            {"title": "Example (writer)", "pageprops": {"wikibase_item": "Q1"},
             "extract": "Example (1809–1893) was a writer."},
            {"title": "Wrong person", "pageprops": {"wikibase_item": "Q3"}, "extract": "Not this person."},
        ]}}
        return SimpleNamespace(ok=True, error_reason=None, response=SimpleNamespace(json=lambda: response))

    found = audit.collect_wikimedia(targets, fetch_entities=fetch, request=request, now=lambda: "fixed")
    assert calls[0][1] == ["Q1", "Q2"]
    assert calls[1][1]["titles"] == "Example (writer)|Wrong person"
    assert all(call[2]["max_retries"] == 2 and call[2]["timeout"] == 10 for call in calls)
    assert calls[0][2]["limiter"] is calls[1][2]["limiter"]
    assert found["Q1"]["wikidata"]["selected"]["birth_year"] == 1810
    alternatives = found["Q1"]["wikidata"]["claims"]["P569"]["claims"]
    assert [c["rank"] for c in alternatives] == ["normal", "preferred"]
    assert alternatives[0]["references"] and alternatives[0]["qualifiers"]
    assert found["Q1"]["wikidata"]["claims"]["P570"]["status"] == "absent"
    assert found["Q1"]["english_wikipedia"]["retrieved_at"] == "fixed"
    assert found["Q2"]["english_wikipedia"]["status"] == "identity_unverified"


@pytest.mark.parametrize("reason,status", [("http_429", "operational_failure"), (None, "absent_entity")])
def test_absence_is_not_a_transport_failure(reason, status):
    targets = {"Q1": person("Example", "Q1", None, None)}
    result = audit.collect_wikimedia(
        targets, fetch_entities=lambda *a, **k: BatchLookupResult({"Q1": {"missing": ""}}, reason),
        request=lambda *a, **k: pytest.fail("No identity-verified title to fetch"),
    )
    assert result["Q1"]["wikidata"]["status"] == status


def test_preview_preserves_retained_evidence_and_exposes_refresh_conflict():
    entry = person("Example", "Q1", 1637, 1715, "Example (1637–1706) was a writer.")
    entry["wikidata"]["death_date"] = "1715-01-01"
    entity = {"claims": {"P570": [claim(1715, "normal")]}}
    entry["wikidata"]["death_time"] = get_life_date_evidence_from_wikidata(entity)["death_time"]
    before = deepcopy(entry)
    result = audit.preview_change(entry, values={"death_year": (1715, 1706),
                                "death_date": ("1715-01-01", None)},
                                live_selected={"death_year": 1715, "death_date": "1715-01-01"})
    assert result["before"]["posting_candidate"] is False
    assert result["after"]["posting_candidate"] is True
    assert result["after"]["production_suffix"] == "(born 1637)"
    assert result["after"]["quality_findings"] == ["structured_year_disagrees_legacy_year"]
    assert result["value_refresh_risk"]["fields"] == ["wikidata.death_year", "wikidata.death_date"]
    assert result["structured_evidence_replacements"] == []
    assert entry == before
    with pytest.raises(ValueError, match="old value"):
        audit.preview_change(entry, values={"death_year": (1600, 1706)})


def test_dataset_audit_flags_short_activity_and_abbreviated_summary_conflict():
    short = person("Example", "Q1", 205, 212, "Example was active from 205–212.")
    reversed_dates = person("Another", "Q2", 1765, 1743, "Another (1705/6–1743) was a writer.")
    reversed_dates["wikidata"]["birth_time"] = get_life_date_evidence_from_wikidata(
        {"claims": {"P569": [claim(1765, "normal")]}})["birth_time"]
    harmless = person("No conflict", "Q3", 1950, None)
    database = {e["title"]: e for e in (short, reversed_dates, harmless)}
    report = audit.scan_dataset(database)
    by_title = {x["title"]: x for x in report["findings"]}
    assert "displayed_point_lifespan_at_most_10_years" in by_title["Example"]["flags"]
    assert "summary_activity_range_matches_canonical_lifespan" in by_title["Example"]["flags"]
    assert by_title["Another"]["summary_conflicts"][0]["summary_years"] == [1705, 1706]
    assert "reversed_canonical_chronology_one_sided_display" in by_title["Another"]["flags"]
    assert "No conflict" not in by_title
    assert report == audit.scan_dataset(dict(reversed(list(database.items()))))
    preview = audit.preview_change(reversed_dates, suppress_sides=("birth",))
    assert preview["after"]["production_suffix"] == "(died 1743)"
    assert preview["before"]["quality_findings"] == preview["after"]["quality_findings"]


def test_cli_replays_fixtures_without_changing_canonical(tmp_path, monkeypatch):
    import json
    folder = tmp_path / "private"
    folder.mkdir()
    entries = [person("Example " + qid, qid, None, None) for qid in audit.QIDS]
    path = folder / "database.jsonl"
    data = serialize_database_entries(entries)
    path.write_bytes(data)
    monkeypatch.setattr(cli, "repository_snapshot", lambda _folder: {"head": "fixed", "origin_main": "fixed"})
    monkeypatch.setattr(cli, "validate_repository", lambda *_args: None)
    monkeypatch.setattr(cli, "collect_wikimedia", lambda *_args: pytest.fail("Replay must not use network"))
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps({qid: {"wikidata": {"status": "operational_failure"},
                                        "english_wikipedia": {"status": "not_verified"}}
                                    for qid in audit.QIDS}))
    output = tmp_path / "report.json"
    argv = ["--data-folder", str(folder), "--observations", str(snapshot), "--json", str(output)]
    assert cli.main(argv) == 0
    first = output.read_bytes()
    report = json.loads(first)
    assert all(r["decision"] != "READY_FOR_REVIEWED_CORRECTION" for r in report["records"])
    assert report["canonical_database_sha256"] == report["canonical_database_sha256_after"]
    assert cli.main(argv) == 0 and output.read_bytes() == first
    assert path.read_bytes() == data and list(folder.iterdir()) == [path]
