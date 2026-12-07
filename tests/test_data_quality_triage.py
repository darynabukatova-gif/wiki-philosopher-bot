import copy

from wiki_philosopher_bot.data_quality_triage import build_exception_triage
from wiki_philosopher_bot.database_schema import make_empty_database_entry


def accepted(title):
    entry = make_empty_database_entry(title)
    entry["evaluation"]["status"] = "accepted"
    entry["summary"]["text"] = "A usable summary."
    entry["wikidata"]["status"] = "available"
    return entry


def time_evidence(year, category, precision, qualifiers=None, circa=False):
    value = {
        "status": "available",
        "property": "P569",
        "raw_time": ("-" if year < 0 else "+") + "{:04d}-00-00T00:00:00Z".format(abs(year)),
        "year": year,
        "precision": precision,
        "precision_kind": category,
        "calendar_model": "http://www.wikidata.org/entity/Q1985727",
        "rank": "preferred",
        "qualifiers": qualifiers or {},
        "qualifier_entity_ids": {"P1480": "Q5727902"} if circa else {},
    }
    return value


def test_deduplicates_findings_and_classifies_coarse_equal_year_artifact():
    entry = accepted("Coarse philosopher")
    entry["wikidata"].update({"qid": None, "birth_year": 500, "death_year": 500})
    bounds = {
        "P1319": {"year": 350},
        "P1326": {"year": 550},
    }
    entry["wikidata"]["birth_time"] = time_evidence(500, "millennium", 6, bounds)
    entry["wikidata"]["death_time"] = time_evidence(500, "millennium", 6, bounds)
    report = build_exception_triage({"Coarse philosopher": entry}, "sha", "fixed")
    record = report["unique_records"][0]
    assert "equal_birth_death_year" in record["finding_categories"]
    assert "identical_or_overlapping_bounded_ranges" in record["finding_categories"]
    assert "accepted_missing_qid" in record["finding_categories"]
    assert record["severity"] == "C. missing-data / coverage gap"
    assert report["accounting"]["unique_affected_philosophers"] == 1
    assert report["accounting"]["appearing_in_multiple_categories"] == 1


def test_exact_reversed_chronology_is_genuine_and_approximate_conflict_is_review():
    reversed_dates = accepted("Reversed exact")
    reversed_dates["wikidata"].update({
        "qid": "Q1", "birth_date": "2000-02-01", "death_date": "1999-02-01",
        "birth_year": 2000, "death_year": 1999,
    })
    conflict = accepted("Approximate mismatch")
    conflict["wikidata"].update({"qid": "Q2", "birth_year": 240})
    conflict["wikidata"]["birth_time"] = time_evidence(245, "year", 9, circa=True)
    report = build_exception_triage({"Reversed exact": reversed_dates, "Approximate mismatch": conflict})
    indexed = {record["title"]: record for record in report["unique_records"]}
    assert indexed["Reversed exact"]["severity"] == "A. likely genuine data inconsistency"
    mismatch = indexed["Approximate mismatch"]
    assert mismatch["conflict_details"][0]["conflict_group"] == "approximate_year"
    assert mismatch["severity"] == "E. needs manual review"


def test_reversed_bce_century_years_remain_a_coarse_chronology_finding():
    entry = accepted("BCE reversed coarse")
    entry["wikidata"].update({"qid": "Q11", "birth_year": -150, "death_year": -200})
    entry["wikidata"]["birth_time"] = time_evidence(-150, "century", 7)
    entry["wikidata"]["death_time"] = time_evidence(-200, "century", 7)
    report = build_exception_triage({"BCE reversed coarse": entry})
    record = report["unique_records"][0]
    assert "death_before_birth_year" in record["finding_categories"]
    assert record["severity"] == "B. coarse historical-date artifact"
    assert "signed-year values place death before birth" in record["severity_reason"]


def test_missing_qid_local_review_and_output_order_are_deterministic():
    missing = accepted("Missing QID")
    missing["wikidata"]["qid"] = None
    missing["quotes"].update({"status": "available", "items": [], "parser_version": 10})
    missing["migration"]["legacy_sources"] = ["legacy entry referenced Q12345"]
    before = copy.deepcopy(missing)
    a = build_exception_triage({"Missing QID": missing}, "sha", "fixed")
    b = build_exception_triage({"Missing QID": missing}, "sha", "fixed")
    assert a == b
    record = a["unique_records"][0]
    local = record["missing_qid_local_review"]
    assert local["summary_available"] is True
    assert local["currently_posting_candidate"] is True
    assert local["legacy_qid_evidence"] == ["Q12345"]
    assert missing == before


def test_triage_does_not_call_wikimedia_or_telegram(monkeypatch):
    import requests

    def forbidden(*args, **kwargs):
        raise AssertionError("read-only triage must not perform network requests")

    monkeypatch.setattr(requests, "get", forbidden)
    monkeypatch.setattr(requests, "post", forbidden)
    entry = accepted("Offline")
    entry["wikidata"].update({"qid": "Q9", "birth_year": 10, "death_year": 10})
    report = build_exception_triage({"Offline": entry}, "sha", "fixed")
    assert report["population"]["accepted_reviewed"] == 1

