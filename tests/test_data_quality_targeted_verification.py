import copy

from wiki_philosopher_bot.data_quality_targeted_verification import build_targeted_verification
from wiki_philosopher_bot.database_schema import make_empty_database_entry


def accepted(title):
    entry = make_empty_database_entry(title)
    entry["evaluation"]["status"] = "accepted"
    entry["summary"].update({"source": "Wikipedia", "text": "A short summary."})
    entry["posting"]["has_been_posted"] = False
    entry["wikidata"].update({"qid": "Q1", "status": "available"})
    return entry


def evidence(year, category="year", precision=9, property_id="P569", circa=False):
    value = {
        "status": "available",
        "property": property_id,
        "raw_time": "+{:04d}-00-00T00:00:00Z".format(year),
        "year": year,
        "precision": precision,
        "precision_kind": category,
        "calendar_model": "http://www.wikidata.org/entity/Q1985727",
        "rank": "normal",
        "qualifiers": {},
    }
    if circa:
        value["qualifier_entity_ids"] = {"P1480": "Q5727902"}
    return value


def targets(*titles):
    return tuple((title, title) for title in titles)


def test_point_year_conflict_retains_exact_claim_and_legacy_comparison():
    entry = accepted("Point conflict")
    entry["wikidata"].update({"birth_year": 1809, "birth_date": "1809-04-03"})
    entry["wikidata"]["birth_time"] = evidence(1810, "day", 11)
    report = build_targeted_verification({"Point conflict": entry}, "sha", "fixed", targets("Point conflict"))
    dossier = report["dossiers"][0]
    assert dossier["phase_10a_10a1_findings"] == ["structured_year_disagrees_legacy_year"]
    assert dossier["conflict_classification"] == ["stale legacy year likely"]
    assert dossier["conflict_comparison"][0]["legacy_year"] == 1809
    assert dossier["conflict_comparison"][0]["structured_selected_year"] == 1810
    assert dossier["conflict_comparison"][0]["precision"] == 11
    assert dossier["conflict_comparison"][0]["exact_date"] == "1809-04-03"
    assert dossier["suggested_next_action"] == "externally verify Wikidata"


def test_approximate_and_coarse_claims_are_reported_as_ambiguous():
    approximate = accepted("Approximate")
    approximate["wikidata"].update({"birth_year": 240})
    approximate["wikidata"]["birth_time"] = evidence(245, "year", 9, circa=True)
    coarse = accepted("Coarse")
    coarse["wikidata"].update({"birth_year": 450})
    coarse["wikidata"]["birth_time"] = evidence(500, "century", 7)
    report = build_targeted_verification(
        {"Approximate": approximate, "Coarse": coarse}, "sha", "fixed",
        targets("Approximate", "Coarse"),
    )
    by_title = {item["title"]: item for item in report["dossiers"]}
    for title in ("Approximate", "Coarse"):
        assert "coarse/approximate claim ambiguity" in by_title[title]["conflict_classification"]
        assert by_title[title]["suggested_next_action"] == "needs human judgment"


def test_reversed_chronology_is_flagged_without_correcting_values():
    entry = accepted("Reversed")
    entry["wikidata"].update({"birth_year": 1765, "death_year": 1743})
    before = copy.deepcopy(entry)
    report = build_targeted_verification({"Reversed": entry}, "sha", "fixed", targets("Reversed"))
    dossier = report["dossiers"][0]
    assert "death_before_birth_year" in dossier["phase_10a_10a1_findings"]
    assert "reversed chronology" in dossier["conflict_classification"]
    assert dossier["canonical_values"]["birth_year"] == 1765
    assert dossier["canonical_values"]["death_year"] == 1743
    assert entry == before


def test_summary_conflict_is_retained_as_prose_not_reconciled():
    entry = accepted("Catherine Test")
    entry["wikidata"].update({"birth_year": 1637, "death_year": 1715})
    entry["wikidata"]["birth_time"] = evidence(1637, "day", 11)
    entry["wikidata"]["death_time"] = evidence(1715, "day", 11, property_id="P570")
    entry["summary"]["text"] = "Catherine Test (1637–1706) was a poet."
    report = build_targeted_verification(
        {"Catherine Test": entry}, "sha", "fixed", targets("Catherine Test")
    )
    dossier = report["dossiers"][0]
    assert "summary_life_date_conflict" in dossier["phase_10a_10a1_findings"]
    assert "summary/canonical disagreement" in dossier["conflict_classification"]
    assert "1637–1706" in dossier["summary"]["canonical_text"]
    assert dossier["suggested_next_action"] == "externally verify Wikipedia/source prose"


def test_output_order_is_deterministic_and_only_requested_targets_are_included():
    first = accepted("Zed")
    second = accepted("Alpha")
    database = {"Zed": first, "Alpha": second, "Unrelated": accepted("Unrelated")}
    requested = targets("Zed", "Alpha")
    a = build_targeted_verification(database, "sha", "fixed", requested)
    b = build_targeted_verification(dict(reversed(list(database.items()))), "sha", "fixed", requested)
    assert a == b
    assert [item["title"] for item in a["dossiers"]] == ["Zed", "Alpha"]
    assert a["scope"]["requested_targets"] == 2


def test_summary_abbreviated_year_range_is_diagnostic_only():
    entry = accepted("William Test")
    entry["wikidata"].update({"birth_year": 1765, "death_year": 1743})
    entry["wikidata"]["birth_time"] = evidence(1765, "year", 9)
    entry["summary"]["text"] = "William Test (1705/6–1743) was a philosopher."
    report = build_targeted_verification(
        {"William Test": entry}, "sha", "fixed", targets("William Test")
    )
    dossier = report["dossiers"][0]
    assert "summary/canonical disagreement" in dossier["conflict_classification"]
    assert dossier["summary"]["review_only_lifespan_text"] == {
        "text": "1705/6–1743", "start": "1705/6", "end": 1743
    }
    assert dossier["canonical_values"]["birth_year"] == 1765

