from wiki_philosopher_bot.life_date_presentation import format_life_dates, format_life_dates_coarse_candidate, format_life_dates_coarse_disambiguated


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
