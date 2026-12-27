"""Pure, reviewable proposed life-date presentation policy (Phase 9B.1)."""

from wiki_philosopher_bot.presentation import format_life_year
from wiki_philosopher_bot.wikipedia_api import classify_wikidata_life_date
from wiki_philosopher_bot.reviewed_life_dates import (
    ACTIVITY_KEY, DISPLAY_KEY, KEY, validate_activity_override,
    validate_display_overrides,
)
from wiki_philosopher_bot.life_date_review_notes import REVIEWED_DISPLAY_OVERRIDES


_POINT = {"day", "month", "year"}
_COARSE_REASONS = {
    "decade": "coarse_decade", "century": "coarse_century",
    "millennium": "coarse_millennium", "broader_than_millennium": "broader_than_millennium",
    "bounded_range": "bounded_range", "unknown": "unknown_precision",
}


def _valid_year(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _side(record, side):
    wikidata = record.get("wikidata", {}) if isinstance(record, dict) else {}
    legacy = wikidata.get(side + "_year")
    evidence = wikidata.get(side + "_time")
    result = {"source": "suppressed", "structured_category": None,
              "selected_year": None, "formatted_year": None,
              "approximate": False, "displayable": False,
              "suppression_reason": None}
    # Display-only reviewed decisions are independent of scalar date reviews.
    # Invalid or wrong-QID metadata is ignored here; schema validation rejects
    # it when a record is persisted, and ignoring it cannot invent a date.
    overrides = wikidata.get(DISPLAY_KEY)
    if isinstance(overrides, dict) and not validate_display_overrides(wikidata):
        decision = overrides.get(side)
        if isinstance(decision, dict) and decision.get("action") == "suppress":
            result["suppression_reason"] = "reviewed_display_suppression"
            result["source"] = "reviewed_display_override"
            return result
    reviews = wikidata.get(KEY, {})
    if side + "_year" in reviews or side + "_date" in reviews and wikidata.get(side + "_date"):
        year = (legacy if side + "_year" in reviews else int(wikidata[side + "_date"][:4]))
        if _valid_year(year):
            result.update(source="reviewed", selected_year=year,
                          formatted_year=format_life_year(year), displayable=True)
        else:
            result["suppression_reason"] = "reviewed_unknown"
        return result
    if evidence is None:
        if _valid_year(legacy):
            result.update(source="legacy_fallback", selected_year=legacy,
                          formatted_year=format_life_year(legacy), displayable=True)
        else:
            result["suppression_reason"] = "unknown"
        return result
    category = classify_wikidata_life_date(evidence)
    result["structured_category"] = category
    if category not in _POINT | {"approximate_year"}:
        result["suppression_reason"] = _COARSE_REASONS.get(category, "unknown_precision")
        return result
    year = evidence.get("year") if isinstance(evidence, dict) else None
    if not _valid_year(year):
        result["suppression_reason"] = "unknown_precision"
        return result
    if _valid_year(legacy) and legacy != year:
        result.update(selected_year=year, suppression_reason="legacy_year_conflict")
        return result
    approximate = category == "approximate_year"
    value = format_life_year(year)
    result.update(source="structured", selected_year=year,
                  formatted_year=("c. " + value if approximate else value),
                  approximate=approximate, displayable=True)
    raw = evidence.get("raw_time") if isinstance(evidence, dict) else None
    legacy_date = wikidata.get(side + "_date")
    if isinstance(legacy_date, str) and category == "day" and isinstance(raw, str):
        result["exact_date_conflict_year_safe"] = legacy_date != raw[1:11]
    return result


def format_life_dates(record):
    """Return a structured proposed compact suffix without mutating records."""
    birth, death = _side(record, "birth"), _side(record, "death")
    if birth["displayable"] and death["displayable"]:
        by, dy = birth["selected_year"], death["selected_year"]
        if by > dy:
            if birth["source"] in ("structured", "reviewed") and death["source"] == "legacy_fallback":
                death.update(source="suppressed", displayable=False, suppression_reason="mixed_chronology_conflict")
            elif death["source"] in ("structured", "reviewed") and birth["source"] == "legacy_fallback":
                birth.update(source="suppressed", displayable=False, suppression_reason="mixed_chronology_conflict")
            elif birth["source"] == death["source"] == "structured":
                birth.update(source="suppressed", displayable=False, suppression_reason="structured_chronology_conflict")
                death.update(source="suppressed", displayable=False, suppression_reason="structured_chronology_conflict")
            else:
                birth.update(source="suppressed", displayable=False, suppression_reason="suspicious_legacy_reverse_chronology")
                death.update(source="suppressed", displayable=False, suppression_reason="suspicious_legacy_reverse_chronology")
        elif by == dy and birth["source"] == death["source"] == "legacy_fallback":
            birth.update(source="suppressed", displayable=False, suppression_reason="suspicious_legacy_equal_years")
            death.update(source="suppressed", displayable=False, suppression_reason="suspicious_legacy_equal_years")
    if birth["displayable"] and death["displayable"]:
        text = "({}–{})".format(birth["formatted_year"], death["formatted_year"])
    elif birth["displayable"]:
        text = "(born {})".format(birth["formatted_year"])
    elif death["displayable"]:
        text = "(died {})".format(death["formatted_year"])
    else:
        text = ""
    return {"text": text, "birth": birth, "death": death}


def format_life_dates_for_production(record):
    """Format a new normal-post record with validated reviewed decisions."""
    candidate = record
    wikidata = record.get("wikidata", {}) if isinstance(record, dict) else {}
    qid = wikidata.get("qid")
    if qid in REVIEWED_DISPLAY_OVERRIDES and DISPLAY_KEY not in wikidata:
        candidate = dict(record)
        candidate["wikidata"] = dict(wikidata)
        candidate["wikidata"][DISPLAY_KEY] = REVIEWED_DISPLAY_OVERRIDES[qid]
    # Seed chronology with reviewed point/range anchors before applying the
    # side-specific decisions.  This prevents an obsolete legacy year on the
    # untouched side from suppressing a valid reviewed display (for example
    # William Dudgeon's reviewed birth alternatives versus death 1743).
    seed = dict(candidate)
    seed_wd = dict(candidate.get("wikidata", {}))
    overrides = seed_wd.get(DISPLAY_KEY)
    if isinstance(overrides, dict) and not validate_display_overrides(seed_wd):
        for side in ("birth", "death"):
            decision = overrides.get(side)
            if not isinstance(decision, dict):
                continue
            action = decision.get("action")
            if action in ("point", "approximate_point", "century_label"):
                seed_wd[side + "_year"] = decision.get("value")
            elif action == "alternative_years":
                values = decision.get("values")
                if isinstance(values, list) and values:
                    seed_wd[side + "_year"] = values[0]
            elif action == "bounded_range":
                bounds = decision.get("bounds", {})
                if isinstance(bounds, dict) and isinstance(bounds.get("earliest"), int):
                    seed_wd[side + "_year"] = bounds["earliest"]
        seed["wikidata"] = seed_wd
    base = format_life_dates_coarse_disambiguated(seed)
    return _apply_reviewed_display_actions(candidate, base)


def _format_bound(year, suffix=""):
    return "c. {}{}".format(format_life_year(year), suffix)


def format_life_dates_coarse_candidate(record):
    """Audit-only candidate: paired P1319/P1326 values are explicit bounds.

    Bare Wikidata century/decade/millennium precision remains suppressed.  This
    intentionally avoids claiming a century interval from its raw anchor year.
    """
    result = format_life_dates(record)
    wikidata = record.get("wikidata", {}) if isinstance(record, dict) else {}
    for side in ("birth", "death"):
        if result[side]["source"] == "reviewed" or result[side]["suppression_reason"] == "reviewed_unknown":
            continue
        evidence = wikidata.get(side + "_time")
        qualifiers = evidence.get("qualifiers") if isinstance(evidence, dict) else None
        earliest = qualifiers.get("P1319") if isinstance(qualifiers, dict) else None
        latest = qualifiers.get("P1326") if isinstance(qualifiers, dict) else None
        if not (isinstance(earliest, dict) and isinstance(latest, dict)
                and _valid_year(earliest.get("year")) and _valid_year(latest.get("year"))):
            continue
        start, end = earliest["year"], latest["year"]
        if start > end:
            continue
        # A single BCE/CE suffix is readable only when both bounds share era.
        if (start < 0) == (end < 0):
            if start < 0:
                label = "c. {}–{} BCE".format(-start, -end)
            else:
                label = "c. {}–{}".format(start, end)
        else:
            label = "{}–{}".format(_format_bound(start), _format_bound(end))
        decision = result[side]
        decision.update(source="structured_range_candidate", selected_year=None,
                        formatted_year=label, approximate=True, displayable=True,
                        suppression_reason=None, structured_category="bounded_range",
                        bounded_start=start, bounded_end=end)
    birth, death = result["birth"], result["death"]
    if birth["displayable"] and death["displayable"]:
        if birth["formatted_year"] == death["formatted_year"]:
            text = "({})".format(birth["formatted_year"])
        else:
            text = "({}–{})".format(birth["formatted_year"], death["formatted_year"])
    elif birth["displayable"]:
        text = "(born {})".format(birth["formatted_year"])
    elif death["displayable"]:
        text = "(died {})".format(death["formatted_year"])
    else:
        text = ""
    result["text"] = text
    return result


def format_life_dates_coarse_disambiguated(record):
    """Audit-only 9B.1b formatting for bounded ranges.

    Range-valued sides are always labelled explicitly. Identical or strongly
    overlapping birth/death ranges are suppressed because they do not establish
    a lifespan interval.
    """
    result = format_life_dates_coarse_candidate(record)
    birth, death = result["birth"], result["death"]
    range_sources = {"structured_range_candidate"}
    if birth.get("source") in range_sources and death.get("source") in range_sources:
        left = (birth.get("bounded_start"), birth.get("bounded_end"))
        right = (death.get("bounded_start"), death.get("bounded_end"))
        overlap = max(left[0], right[0]) <= min(left[1], right[1])
        if left == right or overlap:
            for side in (birth, death):
                side.update(source="suppressed", displayable=False,
                            suppression_reason="overlapping_bounded_ranges")
    birth, death = result["birth"], result["death"]
    if birth["displayable"] and death["displayable"]:
        if birth.get("source") in range_sources or death.get("source") in range_sources:
            text = "(born {}; died {})".format(birth["formatted_year"], death["formatted_year"])
        else:
            text = "({}–{})".format(birth["formatted_year"], death["formatted_year"])
    elif birth["displayable"]:
        text = "(born {})".format(birth["formatted_year"])
    elif death["displayable"]:
        text = "(died {})".format(death["formatted_year"])
    else:
        text = ""
    result["text"] = text
    return result


def _format_signed_year_for_review(year):
    if not _valid_year(year):
        return None
    return format_life_year(year)


def format_reviewed_life_date_decision(decision):
    """Format one validated experimental display decision.

    This function is deliberately not called by the production formatter.  It
    returns ``None`` for suppression/unknown and never converts a coarse source
    anchor into a point year.
    """
    if not isinstance(decision, dict):
        return None
    action = decision.get("action")
    if action in ("suppress", "unknown"):
        return None
    if action == "point":
        return _format_signed_year_for_review(decision.get("value"))
    if action == "approximate_point":
        value = _format_signed_year_for_review(decision.get("value"))
        return "c. " + value if value is not None else None
    if action == "century_label":
        label = decision.get("label")
        return label.strip() if isinstance(label, str) and label.strip() else None
    if action == "bounded_range":
        bounds = decision.get("bounds")
        if not isinstance(bounds, dict):
            return None
        start, end = bounds.get("earliest"), bounds.get("latest")
        if not _valid_year(start) or not _valid_year(end) or start > end:
            return None
        if start < 0 and end < 0:
            return "c. {}–{} BCE".format(-start, -end)
        if start >= 0 and end >= 0:
            return "c. {}–{}".format(start, end)
        return "c. {}–c. {}".format(format_life_year(start), format_life_year(end))
    if action == "alternative_years":
        values = decision.get("values")
        if not isinstance(values, list) or len(values) < 2 or not all(_valid_year(v) for v in values):
            return None
        approximate = decision.get("approximate", True)
        formatted = [("c. " if approximate else "") + format_life_year(value) for value in values]
        return " or ".join(formatted)
    return None


def format_reviewed_activity(record):
    """Return a separate floruit/activity annotation, never a lifespan suffix."""
    wikidata = record.get("wikidata", {}) if isinstance(record, dict) else {}
    activity = wikidata.get(ACTIVITY_KEY)
    if not isinstance(activity, dict) or validate_activity_override(wikidata):
        return {"text": "", "displayable": False, "reason": "invalid_or_absent"}
    period = activity["period"]
    start, end = period["earliest"], period["latest"]
    if start < 0 and end < 0:
        text = "active c. {}–{} BCE".format(-start, -end)
    elif start >= 0 and end >= 0:
        text = "active c. {}–{}".format(start, end)
    else:
        text = "active c. {}–c. {}".format(format_life_year(start), format_life_year(end))
    return {"text": text, "displayable": True, "source": "reviewed_activity"}


def _apply_reviewed_display_actions(record, base):
    """Apply persisted, validated display actions to a base life-date result."""
    result = base
    wikidata = record.get("wikidata", {}) if isinstance(record, dict) else {}
    overrides = wikidata.get(DISPLAY_KEY)
    valid_overrides = isinstance(overrides, dict) and not validate_display_overrides(wikidata)
    if not valid_overrides:
        result["activity"] = format_reviewed_activity(record)
        return result
    range_like = False
    for side in ("birth", "death"):
        decision = overrides.get(side)
        if not isinstance(decision, dict):
            continue
        action = decision.get("action")
        if action in ("suppress", "unknown"):
            result[side].update(source="reviewed_display_override", displayable=False,
                                formatted_year=None, suppression_reason=action)
        else:
            formatted = format_reviewed_life_date_decision(decision)
            if formatted is None:
                result[side].update(source="suppressed", displayable=False,
                                    formatted_year=None, suppression_reason="invalid_reviewed_decision")
            else:
                result[side].update(source="reviewed_display_override", displayable=True,
                                    formatted_year=formatted, selected_year=decision.get("value"),
                                    structured_category=action)
            if action in ("bounded_range", "alternative_years", "century_label"):
                range_like = True
    birth, death = result["birth"], result["death"]
    if birth["displayable"] and death["displayable"]:
        if range_like:
            text = "(born {}; died {})".format(birth["formatted_year"], death["formatted_year"])
        else:
            text = "({}–{})".format(birth["formatted_year"], death["formatted_year"])
    elif birth["displayable"]:
        text = "(born {})".format(birth["formatted_year"])
    elif death["displayable"]:
        text = "(died {})".format(death["formatted_year"])
    else:
        text = ""
    result["text"] = text
    result["activity"] = format_reviewed_activity(record)
    return result


def format_life_dates_experimental(record):
    """Compatibility alias for the reviewed-action formatter.

    Phase 10B.4a promotes the previously experimental actions to production for
    newly prepared messages. Existing records without metadata retain the same
    base result.
    """
    return format_life_dates_for_production(record)
