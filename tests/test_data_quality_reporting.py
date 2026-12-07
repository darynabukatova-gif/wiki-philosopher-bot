import copy
from datetime import datetime, timezone
import hashlib
import json

from wiki_philosopher_bot.data_quality_reporting import (
    build_data_quality_report,
    death_year_precedes_birth_year,
)
from wiki_philosopher_bot.database_schema import (
    make_empty_database_entry,
    make_pending_posting_attempt,
    make_pending_recent_death_notification,
    serialize_database_entries,
)
from wiki_philosopher_bot.config import CURRENT_QUOTE_PARSER_VERSION


def accepted(title):
    entry = make_empty_database_entry(title)
    entry["evaluation"]["status"] = "accepted"
    entry["summary"]["text"] = "A usable summary."
    return entry


def evidence(year, kind="year", precision=9, **extra):
    value = {
        "status": "available",
        "property": "P569",
        "raw_time": "+{:04d}-00-00T00:00:00Z".format(year),
        "year": year,
        "precision": precision,
        "precision_kind": kind,
        "calendar_model": "http://www.wikidata.org/entity/Q1985727",
        "rank": "normal",
    }
    value.update(extra)
    return value


def test_report_separates_population_and_completeness():
    good = accepted("Good")
    good["wikidata"].update({
        "status": "available", "qid": "Q1", "birth_year": 1900,
        "death_year": 1980, "birth_date": "1900-01-02",
        "birth_time": evidence(1900, "day", 11),
    })
    rejected = make_empty_database_entry("Rejected")
    rejected["evaluation"]["status"] = "rejected"
    report = build_data_quality_report({"Rejected": rejected, "Good": good}, generated_at="fixed")
    assert report["population"]["all_canonical_records"]["count"] == 2
    assert report["population"]["semantically_accepted"]["count"] == 1
    assert report["population"]["rejected"]["count"] == 1
    assert report["summaries"]["accepted"]["usable"]["count"] == 1
    assert report["wikidata"]["qid_present"]["count"] == 1
    assert report["life_dates"]["legacy_years"]["both"]["count"] == 1
    assert report["structured_life_evidence"]["precision_categories"]["birth"]["day"] == 1


def test_quote_external_and_posting_outbox_states_are_read_only():
    entry = accepted("Quoted")
    entry["quotes"].update({
        "status": "available",
        "parser_version": CURRENT_QUOTE_PARSER_VERSION,
        "items": [{"text": "A sufficiently long quote."}],
    })
    entry["external_links"] = {
        "wikiquote": "https://en.wikiquote.org/wiki/Quoted",
        "wikisource": None,
        "project_gutenberg": "https://www.gutenberg.org/ebooks/author/1",
    }
    fixed_now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    entry["posting"]["attempts"] = [make_pending_posting_attempt(
        "Quoted", None, "Message", now=fixed_now
    )]
    entry["recent_death_notifications"] = [make_pending_recent_death_notification(
        "Quoted", "Q2", "2025-01-02", "Death message", now=fixed_now
    )]
    before = copy.deepcopy(entry)
    report = build_data_quality_report({"Quoted": entry}, generated_at="fixed")
    assert report["quotes"]["philosophers_with_usable_quotes"] == 1
    assert report["quotes"]["total_usable_quotes"] == 1
    assert report["external_links"]["wikiquote"]["count"] == 1
    assert report["outbox_health"]["normal_philosopher_post_attempts"]["pending"] == 1
    assert report["outbox_health"]["recent_death_notifications"]["pending"] == 1
    assert entry == before


def test_quality_findings_are_deterministic_and_distinguish_missing_data():
    first = accepted("First")
    first["wikidata"].update({"status": "available", "qid": "Q3", "birth_year": 1900, "death_year": 1890})
    second = accepted("Second")
    second["wikidata"].update({"status": "available", "qid": "Q4", "birth_year": 500, "death_year": 500})
    second["wikidata"]["birth_time"] = evidence(501, "year", 9)
    report = build_data_quality_report({"Second": second, "First": first}, generated_at="fixed")
    assert report["data_quality_findings"]["death_before_birth_year"]["count"] == 1
    assert report["data_quality_findings"]["equal_birth_death_year"]["count"] == 1
    assert report["data_quality_findings"]["structured_year_disagrees_legacy_year"]["count"] == 1
    assert report["data_quality_findings"]["accepted_missing_qid"]["count"] == 0
    assert [r["title"] for r in report["data_quality_findings"]["death_before_birth_year"]["records"]] == ["First"]


def test_cli_writes_only_requested_report_and_preserves_database(tmp_path):
    entry = accepted("CLI")
    data_folder = tmp_path / "data"
    data_folder.mkdir()
    database_path = data_folder / "database.jsonl"
    database_path.write_bytes(serialize_database_entries([entry]))
    before = hashlib.sha256(database_path.read_bytes()).hexdigest()
    output = tmp_path / "audit.json"

    from wiki_philosopher_bot.cli.data_quality_report import main
    assert main(["--data-folder", str(data_folder), "--json", str(output)]) == 0
    after = hashlib.sha256(database_path.read_bytes()).hexdigest()
    assert before == after
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["canonical_database_unchanged"] is True
    assert not list(tmp_path.glob("**/*backup*"))


def test_signed_year_chronology_uses_numeric_order_for_bce_and_ce():
    cases = (
        (-200, -150, False),
        (-150, -200, True),
        (100, 150, False),
        (150, 100, True),
        (-10, 20, False),
    )
    for index, (birth, death, expected) in enumerate(cases):
        assert death_year_precedes_birth_year(birth, death) is expected
        entry = accepted("Chronology {}".format(index))
        entry["wikidata"].update({"birth_year": birth, "death_year": death})
        report = build_data_quality_report({entry["title"]: entry})
        matches = report["data_quality_findings"]["death_before_birth_year"]["records"]
        assert bool(matches) is expected
        short_lifespan = report["data_quality_findings"]["positive_ce_apparent_lifespan_le_10"]["records"]
        assert short_lifespan == []

