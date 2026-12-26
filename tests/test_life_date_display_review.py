from wiki_philosopher_bot.database_schema import make_empty_database_entry
from wiki_philosopher_bot.life_date_display_review import _candidate, build_review


def entry(title, qid, birth, death, summary):
    value = make_empty_database_entry(title)
    value["evaluation"]["status"] = "accepted"
    value["summary"]["text"] = summary
    value["wikidata"].update(status="available", qid=qid, birth_year=birth, death_year=death)
    return value


def test_display_review_classifies_activity_and_uncertain_fallback_without_mutation():
    gao = entry("Gao You", "Q5521657", 205, 212, "Gao You was active from 205–212.")
    diogenes = entry("Diogenes Laertius", "Q59138", 180, 240, "Little is definitively known about his life.")
    before = {key: value.copy() for key, value in ((gao["title"], gao), (diogenes["title"], diogenes))}
    report = build_review({gao["title"]: gao, diogenes["title"]: diogenes}, observations={}, generated_at="fixed", canonical_database_sha256="sha")
    rows = {row["qid"]: row for row in report["targets"]}
    assert rows["Q5521657"]["decision"] == "REVIEWED_SOURCE_SAFETY_PREVIEW"
    assert rows["Q5521657"]["proposed_suffix"] == ""
    assert rows["Q59138"]["decision"] == "SUPPRESS_UNCERTAIN_FALLBACK"
    assert rows["Q59138"]["proposed_suffix"] == ""
    assert gao["wikidata"]["birth_year"] == before["Gao You"]["wikidata"]["birth_year"]


def test_display_review_keeps_summary_conflict_as_hold():
    value = entry("Example", "Q999", 1765, 1743, "Example (1705/6–1743) was a philosopher.")
    value["display_title"] = "Example"
    result = _candidate(value)
    assert result["decision"] == "HOLD_SUMMARY_CONFLICT"
    assert result["current"] == result["proposed"]


def test_display_review_is_deterministic_for_record_order():
    first = entry("Athenagoras of Athens", "Q309772", None, 190, "Athenagoras lived during the second half of the 2nd century.")
    second = entry("Diogenes Laertius", "Q59138", 180, 240, "Little is definitively known about his life.")
    a = build_review({first["title"]: first, second["title"]: second}, observations={}, generated_at="fixed")
    b = build_review({second["title"]: second, first["title"]: first}, observations={}, generated_at="fixed")
    assert a == b


def test_phase_10a8d_exact_two_qid_scope():
    gao = entry("Gao You", "Q5521657", 205, 212, "Gao You was active from 205–212.")
    william = entry("William Dudgeon (philosopher)", "Q8008045", 1765, 1743, "William Dudgeon (1705/6–1743) was a philosopher.")
    other = entry("Other", "Q999", 1913, 1960, "Other was a philosopher.")
    report = build_review({x["title"]: x for x in (gao, william, other)}, observations={}, generated_at="fixed", narrow=True)
    rows = {row["qid"]: row for row in report["targets"]}
    assert rows["Q5521657"]["proposed_suffix"] == ""
    assert rows["Q8008045"]["proposed_suffix"] == "(died 1743)"
    assert report["aggregate"]["changed"] == 2
    assert {row["qid"] for row in report["additional_affected_records"]} == {"Q5521657", "Q8008045"}


def test_diodorus_and_python_have_narrow_reviewed_suppression():
    diodorus = entry("Diodorus of Tyre", "Q905827", -150, -200, "Diodorus was active in Athens.")
    python = entry("Python of Aenus", "Q7263937", -350, -400, "Python flourished in the fourth century BC.")
    assert _candidate(diodorus)["proposed"] == ""
    assert _candidate(python)["proposed"] == ""
    unrelated = entry("Unrelated", "Q999", 1913, 1960, "Unrelated was a philosopher.")
    assert _candidate(unrelated)["proposed"] == "(1913–1960)"
