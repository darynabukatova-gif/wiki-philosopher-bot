"""Narrow, read-only dossiers for records selected for Phase 10A.2 review."""

from datetime import date
import re

from wiki_philosopher_bot.data_quality_reporting import death_year_precedes_birth_year
from wiki_philosopher_bot.data_quality_triage import (
    _point_conflicts,
    _recommended_action as _phase_10a1_recommended_action,
    _triage_for_record as _phase_10a1_triage,
)
from wiki_philosopher_bot.database_schema import posting_attempts
from wiki_philosopher_bot.life_date_presentation import format_life_dates_coarse_disambiguated
from wiki_philosopher_bot.presentation import (
    has_definite_summary_life_date_conflict,
    summary_leading_life_year_range,
)
from wiki_philosopher_bot.utils import is_posting_candidate, is_semantically_postable_philosopher
from wiki_philosopher_bot.wikipedia_api import classify_wikidata_life_date


REPORT_SCHEMA_VERSION = 1

# Requested labels map to exact canonical keys. Keep this list intentionally
# small: Phase 10A.2 is a targeted dossier, not another whole-dataset audit.
TARGETS = (
    ("Adolphe Franck", "Adolphe Franck"),
    ("Alan Montefiore", "Alan Montefiore"),
    ("Alex Long", "Alex Long"),
    ("André Malet", "André Malet (philosopher)"),
    ("John Major", "John Major (philosopher)"),
    ("Michael Tye", "Michael Tye (philosopher)"),
    ("Pierre Bardin", "Pierre Bardin"),
    ("Catherine Descartes", "Catherine Descartes"),
    ("Gao You", "Gao You"),
    ("Nicolas d’Orbellis", "Nicolas d'Orbellis"),
    ("William Dudgeon", "William Dudgeon (philosopher)"),
)

_POINT = {"day", "month", "year"}


def _year(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _qualifier_summary(evidence):
    if not isinstance(evidence, dict):
        return None
    qualifiers = evidence.get("qualifiers")
    qualifiers = qualifiers if isinstance(qualifiers, dict) else {}
    result = {}
    for prop, label in (("P1319", "earliest"), ("P1326", "latest")):
        item = qualifiers.get(prop)
        if isinstance(item, dict):
            result[label] = {
                key: item.get(key)
                for key in ("raw_time", "year", "precision", "precision_kind", "calendar_model")
                if item.get(key) is not None
            }
    circa_id = (evidence.get("qualifier_entity_ids") or {}).get("P1480")
    if circa_id:
        result["circa"] = {"entity_id": circa_id}
    return result or None


def _evidence_summary(evidence):
    if not isinstance(evidence, dict):
        return None
    return {
        "property": evidence.get("property"),
        "raw_time": evidence.get("raw_time"),
        "signed_year": evidence.get("year"),
        "precision": evidence.get("precision"),
        "semantic_category": classify_wikidata_life_date(evidence),
        "rank": evidence.get("rank"),
        "calendar_model": evidence.get("calendar_model"),
        "bounds_and_circa": _qualifier_summary(evidence),
        "status": evidence.get("status"),
        "reason": evidence.get("reason"),
    }


def _legacy_migration_evidence(entry, include_summary):
    migration = entry.get("migration") or {}
    if not isinstance(migration, dict):
        migration = {}
    evaluation = entry.get("evaluation") or {}
    old_result = evaluation.get("legacy_result")
    old_values = []
    if isinstance(old_result, dict):
        value = {
            "source": "evaluation.legacy_result",
            "birth_year": old_result.get("birth_w"),
            "death_year": old_result.get("death_w"),
        }
        if include_summary and isinstance(old_result.get("summary"), str):
            value["summary_text"] = old_result["summary"]
        old_values.append(value)
    for conflict in migration.get("conflicts", []) if isinstance(migration, dict) else []:
        if not isinstance(conflict, dict):
            continue
        for source_value in conflict.get("values", []):
            if not isinstance(source_value, dict):
                continue
            value = source_value.get("value")
            if not isinstance(value, dict):
                continue
            result = value.get("legacy_result") if isinstance(value.get("legacy_result"), dict) else value
            item = {
                "source": source_value.get("source"),
                "line_number": source_value.get("line_number"),
                "field": conflict.get("field"),
                "birth_year": result.get("birth_w"),
                "death_year": result.get("death_w"),
            }
            if include_summary and isinstance(result.get("summary"), str):
                item["summary_text"] = result["summary"]
            if item["birth_year"] is not None or item["death_year"] is not None or item.get("summary_text"):
                old_values.append(item)
    # Preserve source order while removing exact duplicate provenance rows.
    unique = []
    seen = set()
    for item in old_values:
        marker = tuple((key, item.get(key)) for key in sorted(item))
        if marker not in seen:
            unique.append(item)
            seen.add(marker)
    return {"legacy_sources": list(migration.get("legacy_sources", [])), "year_evidence": unique}


def _finding_categories(entry):
    wikidata = entry.get("wikidata") or {}
    birth_year, death_year = _year(wikidata.get("birth_year")), _year(wikidata.get("death_year"))
    birth_date, death_date = wikidata.get("birth_date"), wikidata.get("death_date")
    findings = []
    if death_year_precedes_birth_year(birth_year, death_year):
        findings.append("death_before_birth_year")
    if birth_year is not None and death_year is not None and birth_year == death_year:
        findings.append("equal_birth_death_year")
    if birth_year is not None and death_year is not None and birth_year > 0 and death_year > 0 and 0 <= death_year - birth_year <= 10:
        findings.append("positive_ce_apparent_lifespan_le_10")
    parsed_birth = _parse_date(birth_date)
    parsed_death = _parse_date(death_date)
    if parsed_birth and parsed_death and parsed_death < parsed_birth:
        findings.append("exact_date_chronology_impossible")
    for side, exact in (("birth", parsed_birth), ("death", parsed_death)):
        legacy = _year(wikidata.get(side + "_year"))
        if exact and legacy is not None and exact.year != legacy:
            findings.append("exact_date_year_disagrees_stored_year")
    for side in ("birth", "death"):
        evidence = wikidata.get(side + "_time")
        legacy = _year(wikidata.get(side + "_year"))
        selected = _year(evidence.get("year")) if isinstance(evidence, dict) else None
        if (side + "_year" not in wikidata.get("reviewed_life_dates", {})
                and legacy is not None and selected is not None and legacy != selected):
            findings.append("structured_year_disagrees_legacy_year")
            break
    if _has_overlapping_bounds(wikidata.get("birth_time"), wikidata.get("death_time")):
        findings.append("identical_or_overlapping_bounded_ranges")
    if not isinstance(wikidata.get("qid"), str) or not wikidata.get("qid", "").strip():
        findings.append("accepted_missing_qid")
    if wikidata.get("status") == "available" and not any(
        _year(wikidata.get(side + "_year")) is not None
        or isinstance(wikidata.get(side + "_date"), str)
        or isinstance(wikidata.get(side + "_time"), dict)
        for side in ("birth", "death")
    ):
        findings.append("wikidata_available_without_useful_life_evidence")
    if has_definite_summary_life_date_conflict(entry):
        findings.append("summary_life_date_conflict")
    return sorted(set(findings))


def _parse_date(value):
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _bounds(evidence):
    if not isinstance(evidence, dict):
        return None
    qualifiers = evidence.get("qualifiers") or {}
    start = qualifiers.get("P1319")
    end = qualifiers.get("P1326")
    if not isinstance(start, dict) or not isinstance(end, dict):
        return None
    first, last = _year(start.get("year")), _year(end.get("year"))
    return (first, last) if first is not None and last is not None else None


def _has_overlapping_bounds(birth, death):
    left, right = _bounds(birth), _bounds(death)
    return bool(left and right and max(left[0], right[0]) <= min(left[1], right[1]))


def _issue_classification(entry, findings):
    wikidata = entry.get("wikidata") or {}
    categories = [classify_wikidata_life_date(wikidata.get(side + "_time")) for side in ("birth", "death")]
    classes = []
    if (
        "summary_life_date_conflict" in findings
        or "exact_date_year_disagrees_stored_year" in findings
        or _summary_disagrees_with_canonical_or_structured(entry)
    ):
        classes.append("summary/canonical disagreement" if "summary_life_date_conflict" in findings else "exact-date disagreement")
        if _summary_disagrees_with_canonical_or_structured(entry):
            classes[-1] = "summary/canonical disagreement"
    if "structured_year_disagrees_legacy_year" in findings:
        if any(category not in _POINT and category != "unknown" for category in categories):
            classes.append("coarse/approximate claim ambiguity")
        else:
            classes.append("stale legacy year likely")
    if "death_before_birth_year" in findings:
        classes.append("reversed chronology")
        if any(category not in _POINT and category != "unknown" for category in categories):
            classes.append("coarse/approximate claim ambiguity")
    if "exact_date_chronology_impossible" in findings:
        classes.append("reversed chronology")
    if not classes:
        classes.append("insufficient local evidence")
    return list(dict.fromkeys(classes))


def _next_action(entry, findings, classifications):
    if "summary_life_date_conflict" in findings or _summary_disagrees_with_canonical_or_structured(entry):
        return "externally verify Wikipedia/source prose"
    if "structured_year_disagrees_legacy_year" in findings:
        categories = [classify_wikidata_life_date((entry.get("wikidata") or {}).get(side + "_time")) for side in ("birth", "death")]
        if any(category not in _POINT and category != "unknown" for category in categories):
            return "needs human judgment"
        return "externally verify Wikidata"
    if "death_before_birth_year" in findings:
        return "externally verify Wikidata"
    if "positive_ce_apparent_lifespan_le_10" in findings:
        return "needs human judgment"
    return "no action"


def _dossier(requested_title, canonical_title, entry):
    wikidata = entry.get("wikidata") or {}
    summary = (entry.get("summary") or {}).get("text")
    legacy_summary = ((entry.get("evaluation") or {}).get("legacy_result") or {}).get("summary")
    summary_conflict = has_definite_summary_life_date_conflict(entry)
    summary_range = _summary_range_for_review(entry)
    summary_structured_disagreement = _summary_disagrees_with_structured(entry)
    summary_disagreement = _summary_disagrees_with_canonical_or_structured(entry)
    include_legacy_summary = summary_conflict or summary_disagreement
    findings = _finding_categories(entry)
    classifications = _issue_classification(entry, findings)
    action = _next_action(entry, findings, classifications)
    phase_10a1_conflicts = _point_conflicts(entry)
    phase_10a1_severity, phase_10a1_reason = _phase_10a1_triage(
        entry, findings, phase_10a1_conflicts
    )
    phase_10a1_action = _phase_10a1_recommended_action(
        entry, findings, phase_10a1_severity, phase_10a1_conflicts
    )
    display = format_life_dates_coarse_disambiguated(entry)
    birth_evidence = wikidata.get("birth_time")
    death_evidence = wikidata.get("death_time")
    conflict_details = []
    for side, evidence in (("birth", birth_evidence), ("death", death_evidence)):
        if not isinstance(evidence, dict):
            continue
        legacy, selected = _year(wikidata.get(side + "_year")), _year(evidence.get("year"))
        if legacy is not None and selected is not None and legacy != selected:
            category = classify_wikidata_life_date(evidence)
            conflict_details.append({
                "side": side,
                "legacy_year": legacy,
                "structured_selected_year": selected,
                "precision": evidence.get("precision"),
                "semantic_category": category,
                "rank": evidence.get("rank"),
                "calendar_model": evidence.get("calendar_model"),
                "exact_date": wikidata.get(side + "_date"),
                "external_verification_required_before_correction": True,
                "mechanically_clear_only_if_claim_and_subject_are_externally_verified": category in _POINT,
            })
    posting = entry.get("posting") or {}
    attempts = posting_attempts(entry)
    unresolved = [attempt for attempt in attempts if attempt.get("state") in {"pending", "failed", "unknown"}]
    return {
        "requested_name": requested_title,
        "title": canonical_title,
        "qid": wikidata.get("qid"),
        "canonical_values": {
            "birth_year": wikidata.get("birth_year"),
            "death_year": wikidata.get("death_year"),
            "birth_date": wikidata.get("birth_date"),
            "death_date": wikidata.get("death_date"),
            "wikidata_status": wikidata.get("status", "unknown"),
        },
        "structured_evidence": {
            "birth": _evidence_summary(birth_evidence),
            "death": _evidence_summary(death_evidence),
        },
        "legacy_migration_evidence": _legacy_migration_evidence(entry, include_legacy_summary),
        "summary": {
            "canonical_text": summary if summary_conflict or summary_disagreement else None,
            "canonical_leading_year_range": summary_leading_life_year_range(entry) if summary_conflict or summary_disagreement else None,
            "review_only_lifespan_text": summary_range,
            "legacy_processed_text": legacy_summary if include_legacy_summary and isinstance(legacy_summary, str) else None,
            "differs_from_structured_years": summary_structured_disagreement,
            "differs_from_canonical_or_structured_years": summary_disagreement,
        },
        "posting_state": {
            "has_been_posted": posting.get("has_been_posted") is True,
            "currently_posting_candidate": is_posting_candidate(entry),
            "attempts": [
                {key: attempt.get(key) for key in ("attempt_id", "state", "telegram_message_id")}
                for attempt in attempts
            ],
            "unresolved_attempt_ids": [attempt.get("attempt_id") for attempt in unresolved],
        },
        "current_production_life_date_suffix": display["text"],
        "current_display_decisions": {side: display[side] for side in ("birth", "death")},
        "phase_10a_10a1_findings": findings,
        "phase_10a1_triage": {
            "severity": phase_10a1_severity,
            "reason": phase_10a1_reason,
            "recommended_action": phase_10a1_action,
        },
        "conflict_comparison": conflict_details,
        "conflict_classification": classifications,
        "unresolved": _unresolved_description(entry, findings, conflict_details),
        "suggested_next_action": action,
    }


def _unresolved_description(entry, findings, conflicts):
    if "summary_life_date_conflict" in findings or _summary_disagrees_with_canonical_or_structured(entry):
        return "The saved summary gives a different lifespan year than structured dates; local snapshot does not establish which publication/source should govern the prose."
    if "structured_year_disagrees_legacy_year" in findings:
        detail = conflicts[0]
        if detail["semantic_category"] in _POINT:
            return "A retained point-like Wikidata claim disagrees with a legacy integer; the saved snapshot lacks independent source verification, so neither value is corrected here."
        return "At least one structured claim is coarse or approximate; its representative year is not enough to resolve the legacy value or chronology."
    if "death_before_birth_year" in findings:
        wikidata = entry.get("wikidata") or {}
        categories = [classify_wikidata_life_date(wikidata.get(side + "_time")) for side in ("birth", "death")]
        if any(category not in _POINT and category != "unknown" for category in categories):
            return "Stored year order appears reversed, but at least one source is coarse or approximate; representative years do not establish event ordering."
        return "Stored year order appears reversed, but local evidence is not sufficient to choose a corrected date."
    if "positive_ce_apparent_lifespan_le_10" in findings:
        return "The two year-precision claims imply a seven-year lifespan, but no exact dates or independent corroboration are retained."
    return "No local evidence resolves the flagged issue; do not infer a correction from the canonical snapshot alone."


def _summary_range_for_review(entry):
    """Extract only a leading parenthetical range for conflict diagnostics.

    Unlike the strict presentation helper, this accepts abbreviated years such
    as ``1705/6``. It is never treated as authority or used to make a date.
    """
    summary = entry.get("summary") if isinstance(entry, dict) else None
    text = summary.get("text") if isinstance(summary, dict) else None
    if not isinstance(text, str):
        return None
    labels = []
    if isinstance(entry, dict):
        for label in (entry.get("display_title"), entry.get("title")):
            if isinstance(label, str) and label and label not in labels:
                labels.append(label)
    match = None
    for label in labels:
        match = re.match(r"^{}\s*\(([^()]*)\)".format(re.escape(label)), text)
        if match:
            break
    if match is None:
        return None
    label = match.group(1).strip()
    years = re.fullmatch(r"([0-9]{3,4}(?:/[0-9]{1,2})?)\s*[–-]\s*([0-9]{3,4})", label)
    if not years:
        return None
    return {"text": label, "start": years.group(1), "end": int(years.group(2))}


def _summary_disagrees_with_structured(entry):
    summary_range = _summary_range_for_review(entry)
    if not summary_range:
        return False
    wikidata = entry.get("wikidata") or {}
    birth = wikidata.get("birth_time")
    death = wikidata.get("death_time")
    if not isinstance(birth, dict) or not isinstance(death, dict):
        return False
    # Compare only an unambiguous integer beginning year. An abbreviated
    # summary year remains a textual conflict requiring a human to interpret.
    start_text = summary_range["start"].split("/", 1)[0]
    start_year, end_year = _year(birth.get("year")), _year(death.get("year"))
    return start_year is not None and end_year is not None and (
        int(start_text) != start_year or summary_range["end"] != end_year
    )


def _summary_disagrees_with_canonical_or_structured(entry):
    summary_range = _summary_range_for_review(entry)
    if not summary_range:
        return False
    wikidata = entry.get("wikidata") or {}
    start_text = summary_range["start"].split("/", 1)[0]
    start = int(start_text)
    end = summary_range["end"]
    candidates = (
        (_year(wikidata.get("birth_year")), _year(wikidata.get("death_year"))),
        (
            _year((wikidata.get("birth_time") or {}).get("year")) if isinstance(wikidata.get("birth_time"), dict) else None,
            _year((wikidata.get("death_time") or {}).get("year")) if isinstance(wikidata.get("death_time"), dict) else None,
        ),
    )
    return any(
        (birth is not None and birth != start) or (death is not None and death != end)
        for birth, death in candidates
    )


def build_targeted_verification(database, canonical_database_sha256=None, generated_at=None, targets=TARGETS):
    """Build dossiers for only the supplied target titles, in stable order."""
    dossiers = []
    missing = []
    for requested_title, canonical_title in targets:
        entry = database.get(canonical_title)
        if not isinstance(entry, dict):
            missing.append({"requested_name": requested_title, "canonical_title": canonical_title})
            continue
        if not is_semantically_postable_philosopher(entry):
            dossiers.append({
                "requested_name": requested_title,
                "title": canonical_title,
                "qid": (entry.get("wikidata") or {}).get("qid"),
                "error": "record is not semantically accepted under current project predicate",
            })
            continue
        dossiers.append(_dossier(requested_title, canonical_title, entry))
    return {
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "operation": "targeted_data_quality_verification",
        "generated_at": generated_at,
        "canonical_database_sha256": canonical_database_sha256,
        "scope": {
            "canonical_record_count": len(database),
            "requested_targets": len(targets),
            "dossiers_created": len(dossiers),
            "missing_targets": missing,
            "read_only": True,
            "network_access": False,
        },
        "dossiers": dossiers,
        "terminal_rows": [
            {
                "title": item.get("title"),
                "issue": _terminal_issue(item),
                "local_evidence_strength": _evidence_strength(item),
                "suggested_next_action": item.get("suggested_next_action"),
            }
            for item in dossiers if "error" not in item
        ],
    }


def _evidence_strength(dossier):
    evidence = dossier.get("structured_evidence") or {}
    categories = {
        (side.get("semantic_category") if isinstance(side, dict) else None)
        for side in evidence.values()
    }
    categories.discard(None)
    if categories and categories.issubset({"day", "month"}):
        return "day/month precision"
    if "day" in categories or "month" in categories:
        return "year + day precision" if "year" in categories else "mixed precision"
    if "year" in categories or "approximate_year" in categories:
        return "year precision"
    if categories:
        return "coarse/ambiguous structured evidence"
    return "legacy values only"


def _terminal_issue(dossier):
    findings = set(dossier.get("phase_10a_10a1_findings", []))
    has_structured_conflict = "structured_year_disagrees_legacy_year" in findings
    has_summary_conflict = (
        "summary_life_date_conflict" in findings
        or dossier.get("summary", {}).get("differs_from_canonical_or_structured_years")
    )
    reversed_years = "death_before_birth_year" in findings
    coarse_ambiguity = "coarse/approximate claim ambiguity" in dossier.get("conflict_classification", [])
    if has_structured_conflict and has_summary_conflict:
        return "legacy/Wikidata + summary conflict"
    if has_summary_conflict and reversed_years:
        return "summary conflict; reversed years"
    if has_structured_conflict:
        return "legacy/Wikidata year mismatch"
    if has_summary_conflict:
        return "summary/canonical conflict"
    if reversed_years and coarse_ambiguity:
        return "reversed; coarse/approx ambiguity"
    if reversed_years:
        return "reversed year order"
    if "positive_ce_apparent_lifespan_le_10" in findings:
        return "short lifespan review"
    return "insufficient local evidence"
