from wiki_philosopher_bot.life_date_presentation import (format_life_dates,
    format_life_dates_coarse_candidate, format_life_dates_coarse_disambiguated,
    format_life_dates_experimental, format_life_dates_for_production,
    format_reviewed_activity, format_reviewed_life_date_decision)
from wiki_philosopher_bot.database_schema import validate_database_entry
from wiki_philosopher_bot.reviewed_life_dates import validate_activity_override, validate_display_overrides


def record(birth=None, death=None, birth_time=None, death_time=None):
    return {"wikidata": {"birth_year": birth, "death_year": death,
                         "birth_time": birth_time, "death_time": death_time}}


def evidence(year, kind="year", **extra):
    value = {"status": "available", "year": year, "precision_kind": kind}
    value.update(extra)
    return value


def test_vatsyayana_coarse_bounded_range_suppresses_legacy_500_pair():
    coarse = evidence(500, "millennium", qualifiers={"P1319": {"year": 350}, "P1326": {"year": 550}})
    result = format_life_dates(record(500, 500, coarse, coarse))
    assert result["text"] == ""
    assert result["birth"]["suppression_reason"] == "bounded_range"


def test_approximate_bce_and_mixed_years_format_compactly():
    result = format_life_dates(record(-490, -430, evidence(-490, "year", qualifier_entity_ids={"P1480": "Q5727902"}), evidence(-430, "year", qualifier_entity_ids={"P1480": "Q5727902"})))
    assert result["text"] == "(c. 490 BCE–c. 430 BCE)"
    assert format_life_dates(record(240, 325, evidence(240), evidence(325, "year", qualifier_entity_ids={"P1480": "Q5727902"})))["text"] == "(240–c. 325)"


def test_structured_legacy_conflict_suppresses_only_conflicting_side():
    result = format_life_dates(record(1809, 1900, evidence(1810, "day"), evidence(1900, "day")))
    assert result["text"] == "(died 1900)"
    assert result["birth"]["suppression_reason"] == "legacy_year_conflict"


def test_same_year_exact_date_conflict_remains_year_safe():
    value = record(1960, None, evidence(1960, "day", raw_time="+1960-02-12T00:00:00Z"))
    value["wikidata"]["birth_date"] = "1960-02-20"
    result = format_life_dates(value)
    assert result["text"] == "(born 1960)"
    assert result["birth"]["exact_date_conflict_year_safe"] is True


def test_legacy_fallback_equal_and_reverse_are_suppressed_but_bce_valid_is_kept():
    assert format_life_dates(record(500, 500))["text"] == ""
    assert format_life_dates(record(2000, 1900))["text"] == ""
    assert format_life_dates(record(-500, -400))["text"] == "(500 BCE–400 BCE)"


def test_coarse_structured_evidence_never_falls_back_to_legacy_year():
    result = format_life_dates(record(500, 600, evidence(500, "century"), None))
    assert result["text"] == "(died 600)"
    assert result["birth"]["source"] == "suppressed"

def test_coarse_candidate_uses_only_explicit_bounds():
    result = format_life_dates_coarse_candidate(record(500, 500, evidence(500, "millennium", qualifiers={"P1319": {"year": 350}, "P1326": {"year": 550}}), evidence(500, "millennium", qualifiers={"P1319": {"year": 350}, "P1326": {"year": 550}})))
    assert result["text"] == "(c. 350–550)"
    assert format_life_dates_coarse_candidate(record(500, 500, evidence(500, "century"), evidence(500, "century")))["text"] == ""

def test_coarse_candidate_formats_bce_bounds():
    value = record(-550, None, evidence(-550, "century", qualifiers={"P1319": {"year": -586}, "P1326": {"year": -569}}), None)
    assert format_life_dates_coarse_candidate(value)["text"] == "(born c. 586–569 BCE)"

def test_disambiguated_formatter_labels_range_sides():
    birth = evidence(175, "year")
    death = evidence(242, "century", qualifiers={"P1319": {"year": 240}, "P1326": {"year": 245}})
    assert format_life_dates_coarse_disambiguated(record(175, 242, birth, death))["text"] == "(born 175; died c. 240–245)"

def test_disambiguated_formatter_suppresses_identical_ranges():
    bounded = evidence(500, "millennium", qualifiers={"P1319": {"year": 350}, "P1326": {"year": 550}})
    result = format_life_dates_coarse_disambiguated(record(500, 500, bounded, bounded))
    assert result["text"] == ""
    assert result["birth"]["suppression_reason"] == "overlapping_bounded_ranges"

def test_disambiguated_formatter_keeps_nonoverlapping_ranges_explicit():
    birth = evidence(-427, "decade", qualifiers={"P1319": {"year": -428}, "P1326": {"year": -427}})
    death = evidence(-347, "decade", qualifiers={"P1319": {"year": -348}, "P1326": {"year": -347}})
    result = format_life_dates_coarse_disambiguated(record(-427, -347, birth, death))
    assert result["text"] == "(born c. 428–427 BCE; died c. 348–347 BCE)"


def test_reviewed_display_override_suppresses_only_bound_qid_side():
    value = record(205, 212, evidence(205), evidence(212))
    value["wikidata"]["qid"] = "Q5521657"
    value["wikidata"]["reviewed_life_date_display"] = {
        side: {"action": "suppress", "qid": "Q5521657", "reason": "activity period",
               "source_urls": ["https://example.org/review"],
               "reviewed_at": "2026-12-26T00:00:00Z"}
        for side in ("birth", "death")
    }
    assert format_life_dates_coarse_disambiguated(value)["text"] == ""


def test_reviewed_display_override_wrong_qid_is_ignored_and_schema_rejects():
    value = record(1765, 1743, evidence(1765), None)
    value["wikidata"]["qid"] = "Q8008045"
    value["wikidata"]["reviewed_life_date_display"] = {
        "birth": {"action": "suppress", "qid": "Q999", "reason": "wrong",
                   "source_urls": ["https://example.org/review"],
                   "reviewed_at": "2026-12-26T00:00:00Z"}
    }
    assert format_life_dates_coarse_disambiguated(value)["text"] == "(born 1765)"
    assert any("QID" in error for error in validate_display_overrides(value["wikidata"]))


def test_production_formatter_applies_only_the_two_reviewed_qid_overrides():
    gao = record(205, 212, evidence(205), evidence(212))
    gao["wikidata"]["qid"] = "Q5521657"
    william = record(1765, 1743, evidence(1765), None)
    william["wikidata"]["qid"] = "Q8008045"
    unrelated = record(1913, 1960, evidence(1913), evidence(1960))
    unrelated["wikidata"]["qid"] = "Q999"
    assert format_life_dates_for_production(gao)["text"] == ""
    assert format_life_dates_for_production(william)["text"] == "(died 1743)"
    assert format_life_dates_for_production(unrelated)["text"] == "(1913–1960)"


def test_production_formatter_suppresses_diodorus_and_python_only():
    diodorus = record(-150, -200, evidence(-150, "century"), evidence(-200, "century"))
    diodorus["wikidata"]["qid"] = "Q905827"
    python = record(-350, -400, evidence(-350, "century"), evidence(-400, "century"))
    python["wikidata"]["qid"] = "Q7263937"
    unrelated = record(1913, 1960, evidence(1913), evidence(1960))
    unrelated["wikidata"]["qid"] = "Q999"
    assert format_life_dates_for_production(diodorus)["text"] == ""
    assert format_life_dates_for_production(python)["text"] == ""
    assert format_life_dates_for_production(unrelated)["text"] == "(1913–1960)"


def reviewed(action, qid="Q1", **extra):
    value = {"action": action, "qid": qid, "reason": "reviewed fixture",
             "source_urls": ["https://example.org/review"],
             "reviewed_at": "2026-12-26T00:00:00Z"}
    value.update(extra)
    return value


def test_experimental_display_actions_cover_point_approximate_range_alternative_and_century():
    assert format_reviewed_life_date_decision(reviewed("point", value=-490)) == "490 BCE"
    assert format_reviewed_life_date_decision(reviewed("approximate_point", value=245)) == "c. 245"
    assert format_reviewed_life_date_decision(reviewed("bounded_range", bounds={"earliest": -586, "latest": -569})) == "c. 586–569 BCE"
    assert format_reviewed_life_date_decision(reviewed("alternative_years", values=[1467, 1469])) == "c. 1467 or c. 1469"
    assert format_reviewed_life_date_decision(reviewed("century_label", value=-500, label="5th century BCE")) == "5th century BCE"


def test_alternative_years_explicitly_control_approximation_and_keep_legacy_default():
    assert format_reviewed_life_date_decision(reviewed("alternative_years", values=[1705, 1706], approximate=False)) == "1705 or 1706"
    assert format_reviewed_life_date_decision(reviewed("alternative_years", values=[-412, -403], approximate=True)) == "c. 412 BCE or c. 403 BCE"
    assert format_reviewed_life_date_decision(reviewed("alternative_years", values=[1467, 1469])) == "c. 1467 or c. 1469"


def test_reviewed_metadata_is_qid_bound_and_production_uses_valid_actions():
    value = record(1467, 1550, evidence(1469), evidence(1550))
    value["wikidata"]["qid"] = "Q579194"
    value["wikidata"]["reviewed_life_date_display"] = {"birth": reviewed("alternative_years", "Q579194", values=[1467, 1469])}
    assert format_life_dates_experimental(value)["text"] == "(born c. 1467 or c. 1469; died 1550)"
    assert format_life_dates_for_production(value)["text"] == "(born c. 1467 or c. 1469; died 1550)"
    wrong = record(1467, 1550, evidence(1469), evidence(1550))
    wrong["wikidata"].update(qid="Q579194", reviewed_life_date_display={"birth": reviewed("point", "Q999", value=1467)})
    assert validate_display_overrides(wrong["wikidata"])
    assert format_life_dates_experimental(wrong)["text"] == "(died 1550)"


def test_activity_period_is_separate_from_lifespan():
    value = record(-150, -200, evidence(-150, "century"), evidence(-200, "century"))
    value["wikidata"].update(qid="Q905827", reviewed_life_date_activity={
        "action": "floruit", "qid": "Q905827", "reason": "activity evidence",
        "source_urls": ["https://example.org/activity"],
        "reviewed_at": "2026-12-26T00:00:00Z",
        "period": {"earliest": -118, "latest": -110},
    })
    assert validate_activity_override(value["wikidata"]) == []
    result = format_life_dates_experimental(value)
    assert result["text"] == ""
    assert result["activity"]["text"] == "active c. 118–110 BCE"
    assert format_reviewed_activity(value)["text"] == "active c. 118–110 BCE"


def test_unknown_and_suppress_are_distinct_but_both_omit_suffix():
    for action in ("unknown", "suppress"):
        value = record(1913, 1960, evidence(1913), evidence(1960))
        value["wikidata"].update(qid="Q1", reviewed_life_date_display={"birth": reviewed(action)})
        result = format_life_dates_experimental(value)
        assert result["text"] == "(died 1960)"
        assert result["birth"]["suppression_reason"] == action


def test_invalid_action_specific_values_are_rejected():
    base = {"qid": "Q1", "reason": "x", "source_urls": ["https://example.org"], "reviewed_at": "2026-12-26T00:00:00Z"}
    for decision in [
        {**base, "action": "point", "value": "1913"},
        {**base, "action": "bounded_range", "bounds": {"earliest": 1960, "latest": 1913}},
        {**base, "action": "alternative_years", "values": [1913]},
        {**base, "action": "century_label", "value": -500},
    ]:
        assert validate_display_overrides({"qid": "Q1", "reviewed_life_date_display": {"birth": decision}})
    invalid_approximation = reviewed("alternative_years", approximate="false", values=[1705, 1706])
    assert validate_display_overrides({"qid": "Q1", "reviewed_life_date_display": {"birth": invalid_approximation}})


def test_phase10b4a_reviewed_alternative_headings():
    from wiki_philosopher_bot.reviewed_display_application import PLAN

    headings = {
        "Q8008045": ("William Dudgeon", "(born 1705 or 1706; died 1743)"),
        "Q59180": ("Diogenes", "(born c. 412 BCE or c. 403 BCE; died c. 323 BCE)"),
        "Q310916": ("Iamblichus", "(born c. 242 or c. 245; died c. 325)"),
    }
    for qid, (title, expected_suffix) in headings.items():
        plan = PLAN[qid]
        value = record(plan["expected"]["birth_year"], plan["expected"]["death_year"])
        if qid == "Q59180":
            value["wikidata"]["death_time"] = evidence(
                -323, "year", qualifier_entity_ids={"P1480": "Q5727902"})
        display = {side: {**decision, "qid": qid,
                          "reviewed_at": "2026-12-27T00:00:00Z"}
                   for side, decision in plan["display"].items()}
        value["wikidata"].update(qid=qid, reviewed_life_date_display=display)
        assert "{} {}".format(title, format_life_dates_for_production(value)["text"]) == title + " " + expected_suffix
