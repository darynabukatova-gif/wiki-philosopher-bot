"""Read-only triage of the concrete findings in a Phase 10A quality report."""

from collections import Counter, defaultdict
import re

from wiki_philosopher_bot.data_quality_reporting import (
    build_data_quality_report,
    death_year_precedes_birth_year,
)
from wiki_philosopher_bot.presentation import summary_leading_life_year_range
from wiki_philosopher_bot.utils import (
    has_current_usable_quotes,
    has_usable_posting_summary,
    is_posting_candidate,
    is_semantically_postable_philosopher,
)
from wiki_philosopher_bot.wikipedia_api import classify_wikidata_life_date


_QID_RE = re.compile(r"\bQ[1-9][0-9]*\b")
_POINT_CATEGORIES = {"day", "month", "year"}
_COARSE_CATEGORIES = {
    "decade", "century", "millennium", "broader_than_millennium",
    "bounded_range",
}
_FINDING_KEYS = (
    "death_before_birth_year",
    "equal_birth_death_year",
    "positive_ce_apparent_lifespan_le_10",
    "exact_date_chronology_impossible",
    "exact_date_year_disagrees_stored_year",
    "structured_year_disagrees_legacy_year",
    "identical_or_overlapping_bounded_ranges",
    "accepted_missing_qid",
    "wikidata_available_without_useful_life_evidence",
    "summary_life_date_conflict",
)


def _range(evidence):
    qualifiers = evidence.get("qualifiers") if isinstance(evidence, dict) else None
    if not isinstance(qualifiers, dict):
        return None
    result = {}
    for prop, label in (("P1319", "earliest"), ("P1326", "latest")):
        item = qualifiers.get(prop)
        if isinstance(item, dict):
            year = item.get("year")
            if isinstance(year, int) and not isinstance(year, bool):
                result[label] = year
    return result or None


def _evidence_summary(evidence):
    if not isinstance(evidence, dict):
        return None
    category = classify_wikidata_life_date(evidence)
    return {
        "status": evidence.get("status"),
        "category": category,
        "selected_year": evidence.get("year"),
        "raw_time": evidence.get("raw_time"),
        "precision": evidence.get("precision"),
        "precision_kind": evidence.get("precision_kind"),
        "bounds": _range(evidence),
        "calendar_model": evidence.get("calendar_model"),
        "rank": evidence.get("rank"),
        "circa": bool(
            (evidence.get("qualifier_entity_ids") or {}).get("P1480")
            == "Q5727902"
        ),
    }


def _legacy_qid_evidence(entry):
    migration = entry.get("migration") if isinstance(entry, dict) else None
    if not isinstance(migration, dict):
        return []
    import json
    serialized = json.dumps(migration, ensure_ascii=False, sort_keys=True)
    return sorted(set(_QID_RE.findall(serialized)))


def _summary_life_text(entry, include):
    if not include:
        return None
    summary = entry.get("summary") if isinstance(entry, dict) else None
    text = summary.get("text") if isinstance(summary, dict) else None
    return text if isinstance(text, str) else None


def _point_conflicts(record):
    result = []
    wikidata = record.get("wikidata") or {}
    for side in ("birth", "death"):
        if side + "_year" in wikidata.get("reviewed_life_dates", {}):
            continue
        evidence = wikidata.get(side + "_time")
        if not isinstance(evidence, dict):
            continue
        category = classify_wikidata_life_date(evidence)
        legacy = wikidata.get(side + "_year")
        selected = evidence.get("year")
        if isinstance(legacy, int) and isinstance(selected, int) and legacy != selected:
            result.append({
                "side": side,
                "category": category,
                "legacy_year": legacy,
                "selected_year": selected,
                "conflict_group": (
                    "structured_point_date" if category in _POINT_CATEGORIES
                    else "approximate_year" if category == "approximate_year"
                    else "coarse_or_range"
                ),
            })
    return result


def _cause_for_lifespan(record, finding_key):
    wikidata = record.get("wikidata") or {}
    birth = classify_wikidata_life_date(wikidata.get("birth_time"))
    death = classify_wikidata_life_date(wikidata.get("death_time"))
    b_year, d_year = wikidata.get("birth_year"), wikidata.get("death_year")
    if finding_key == "death_before_birth_year" and death_year_precedes_birth_year(b_year, d_year):
        return "Signed chronological years place death ({}) before birth ({}); precision and source evidence determine whether this is a genuine conflict.".format(d_year, b_year)
    if birth in _COARSE_CATEGORIES or death in _COARSE_CATEGORIES:
        return "coarse structured precision can collapse distinct events to the same/reversed representative year"
    if wikidata.get("birth_date") or wikidata.get("death_date"):
        return "exact-date evidence is available on at least one side; compare it before interpreting year anomaly"
    if b_year is None or d_year is None:
        return "one or both exact/legacy year values are missing"
    if birth in _POINT_CATEGORIES and death in _POINT_CATEGORIES:
        return "structured point-year evidence contradicts the stored year ordering"
    return "legacy integer years alone do not establish the underlying date precision"


def _triage_for_record(record, keys, conflict_details):
    keyset = set(keys)
    wikidata = record.get("wikidata") or {}
    categories = {
        side: classify_wikidata_life_date(wikidata.get(side + "_time"))
        for side in ("birth", "death")
    }
    if "exact_date_chronology_impossible" in keyset or "exact_date_year_disagrees_stored_year" in keyset:
        return "A. likely genuine data inconsistency", "Exact-date chronology/year evidence conflicts with stored canonical dates or years."
    if "summary_life_date_conflict" in keyset:
        return "E. needs manual review", "A definite life-year range in the summary differs from structured years; prose is not authoritative enough to rewrite either source."
    if "accepted_missing_qid" in keyset:
        return "C. missing-data / coverage gap", "The accepted record has no canonical QID; local legacy provenance was checked separately."
    if "wikidata_available_without_useful_life_evidence" in keyset:
        return "C. missing-data / coverage gap", "Wikidata is marked available, but no usable legacy or structured life-date value is retained locally."
    if "structured_year_disagrees_legacy_year" in keyset:
        if conflict_details and all(item["conflict_group"] == "coarse_or_range" for item in conflict_details):
            return "D. harmless representational difference", "Coarse/range structured evidence differs from a lossy legacy representative year; preserve both without point-year correction."
        if conflict_details and all(item["conflict_group"] == "approximate_year" for item in conflict_details):
            return "E. needs manual review", "Approximate structured year differs from the legacy year; a source review is needed before choosing a canonical point year."
        if conflict_details and all(item["conflict_group"] == "structured_point_date" for item in conflict_details):
            return "A. likely genuine data inconsistency", "Day/month/year-precision structured evidence contradicts the legacy year; it is a plausible canonical-correction candidate, but this report does not choose which value is authoritative."
        return "E. needs manual review", "Mixed precision or source evidence conflicts across sides; retain the values and review sources before any canonical decision."
    if keyset & {"death_before_birth_year", "equal_birth_death_year", "positive_ce_apparent_lifespan_le_10", "identical_or_overlapping_bounded_ranges"}:
        if (
            "identical_or_overlapping_bounded_ranges" in keyset
            or all(category in _COARSE_CATEGORIES for category in categories.values())
        ):
            if "death_before_birth_year" in keyset:
                return "B. coarse historical-date artifact", "The signed-year values place death before birth, but both retained claims are coarse; these representative years do not establish exact event chronology."
            return "B. coarse historical-date artifact", "At least one side is coarse or range-qualified; the year-level anomaly is not evidence of a literal lifespan."
        if any(category in _COARSE_CATEGORIES for category in categories.values()):
            return "E. needs manual review", "Mixed coarse and point-like/unknown evidence does not establish chronology; inspect source claims before correction."
        if "death_before_birth_year" in keyset:
            return "E. needs manual review", "Stored years appear reversed and require source/date review; do not infer a correction from years alone."
        return "E. needs manual review", "Equal or very short point-year values are review signals only; available precision does not establish that the years are harmless placeholders."
    return "D. harmless representational difference", "The source and finding are preserved for review; no automatic correction is warranted."


def _recommended_action(record, keys, severity, conflict_details):
    keyset = set(keys)
    if "accepted_missing_qid" in keyset:
        return "missing-QID enrichment candidate"
    if "summary_life_date_conflict" in keyset or "exact_date_chronology_impossible" in keyset:
        return "candidate for manual source review"
    if "exact_date_year_disagrees_stored_year" in keyset:
        return "candidate for canonical correction"
    if "structured_year_disagrees_legacy_year" in keyset:
        if conflict_details and all(item["conflict_group"] in ("coarse_or_range", "approximate_year") for item in conflict_details):
            return "presentation already handles safely"
        if conflict_details and all(item["conflict_group"] == "structured_point_date" for item in conflict_details):
            return "candidate for canonical correction"
        return "candidate for manual source review"
    if "wikidata_available_without_useful_life_evidence" in keyset:
        return "future Wikidata refresh may resolve"
    if severity.startswith("B.") or severity.startswith("D."):
        return "no action"
    if severity.startswith("A.") or severity.startswith("E."):
        return "candidate for manual source review"
    return "no action"


def build_exception_triage(database, canonical_database_sha256=None, generated_at=None):
    """Return deterministic category detail and a deduplicated triage view."""
    base = build_data_quality_report(database, canonical_database_sha256, generated_at)
    accepted = {
        title: entry for title, entry in sorted(database.items())
        if is_semantically_postable_philosopher(entry)
    }
    category_records = {}
    unique_keys = defaultdict(set)
    for key in _FINDING_KEYS:
        detail = base["data_quality_findings"].get(key, {"records": []})["records"]
        titles = [item["title"] for item in detail]
        category_records[key] = []
        for title in titles:
            unique_keys[title].add(key)

    unique_records = []
    severity_counts = Counter()
    action_counts = Counter()
    conflict_groups = Counter()
    for title in sorted(unique_keys):
        entry = accepted[title]
        wikidata = entry.get("wikidata") or {}
        keys = sorted(unique_keys[title])
        keyset = set(keys)
        conflict_details = _point_conflicts(entry)
        for item in conflict_details:
            conflict_groups[item["conflict_group"]] += 1
        severity, reason = _triage_for_record(entry, keys, conflict_details)
        action = _recommended_action(entry, keys, severity, conflict_details)
        severity_counts[severity] += 1
        action_counts[action] += 1
        summary_conflict = "summary_life_date_conflict" in keys
        item = {
            "title": title,
            "qid": (wikidata.get("qid") if isinstance(wikidata.get("qid"), str) else None),
            "birth_year": wikidata.get("birth_year"),
            "death_year": wikidata.get("death_year"),
            "birth_date": wikidata.get("birth_date"),
            "death_date": wikidata.get("death_date"),
            "birth_time": _evidence_summary(wikidata.get("birth_time")),
            "death_time": _evidence_summary(wikidata.get("death_time")),
            "wikidata_status": wikidata.get("status", "unknown"),
            "summary_text": _summary_life_text(entry, summary_conflict),
            "finding_categories": keys,
            "conflict_details": conflict_details,
            "severity": severity,
            "severity_reason": reason,
            "recommended_action": action,
        }
        lifespan_keys = keyset.intersection({
            "death_before_birth_year", "equal_birth_death_year",
            "positive_ce_apparent_lifespan_le_10",
        })
        if lifespan_keys:
            item["lifespan_anomaly_interpretation"] = {
                key: _cause_for_lifespan(entry, key)
                for key in sorted(lifespan_keys)
            }
        if "accepted_missing_qid" in keys:
            quote_data = entry.get("quotes") or {}
            item["missing_qid_local_review"] = {
                "summary_available": has_usable_posting_summary(entry),
                "quotes_available": has_current_usable_quotes(entry),
                "quote_status": quote_data.get("status", "unknown"),
                "quote_item_count": len(quote_data.get("items", [])) if isinstance(quote_data.get("items"), list) else 0,
                "already_posted": (entry.get("posting") or {}).get("has_been_posted") is True,
                "currently_posting_candidate": is_posting_candidate(entry),
                "external_links_present": sorted(
                    key for key, value in (entry.get("external_links") or {}).items() if value
                ),
                "legacy_qid_evidence": _legacy_qid_evidence(entry),
            }
        if "wikidata_available_without_useful_life_evidence" in keys:
            item["life_evidence_diagnostics"] = {
                side: {
                    "legacy_year": wikidata.get(side + "_year"),
                    "exact_date": wikidata.get(side + "_date"),
                    "structured_status": (wikidata.get(side + "_time") or {}).get("status") if isinstance(wikidata.get(side + "_time"), dict) else None,
                    "structured_reason": (wikidata.get(side + "_time") or {}).get("reason") if isinstance(wikidata.get(side + "_time"), dict) else None,
                    "local_claim_diagnostic": (wikidata.get(side + "_time") or {}).get("diagnostic") if isinstance(wikidata.get(side + "_time"), dict) else None,
                    "classification": (
                        "malformed_or_unsupported_retained_evidence"
                        if isinstance(wikidata.get(side + "_time"), dict)
                        and wikidata[side + "_time"].get("status") == "malformed"
                        else "no_retained_evidence; claim absence cannot be inferred from this snapshot"
                        if wikidata.get(side + "_time") is None
                        else "retained_structured_evidence"
                    ),
                }
                for side in ("birth", "death")
            }
        if summary_conflict:
            item["summary_life_date_comparison"] = {
                "summary_year_range": summary_leading_life_year_range(entry),
                "legacy_years": {"birth": wikidata.get("birth_year"), "death": wikidata.get("death_year")},
                "structured_years": {
                    "birth": (wikidata.get("birth_time") or {}).get("year") if isinstance(wikidata.get("birth_time"), dict) else None,
                    "death": (wikidata.get("death_time") or {}).get("year") if isinstance(wikidata.get("death_time"), dict) else None,
                },
            }
        unique_records.append(item)

    for key in _FINDING_KEYS:
        details = base["data_quality_findings"].get(key, {}).get("records", [])
        for source_item in details:
            title = source_item["title"]
            triage_item = next(item for item in unique_records if item["title"] == title)
            category_records[key].append({
                "title": title,
                "qid": triage_item["qid"],
                "birth_year": triage_item["birth_year"],
                "death_year": triage_item["death_year"],
                "birth_date": triage_item["birth_date"],
                "death_date": triage_item["death_date"],
                "birth_time": triage_item["birth_time"],
                "death_time": triage_item["death_time"],
                "wikidata_status": triage_item["wikidata_status"],
                "summary_text": triage_item["summary_text"],
                "finding_categories": triage_item["finding_categories"],
                "source_finding_details": source_item,
                "severity": triage_item["severity"],
                "recommended_action": triage_item["recommended_action"],
            })
    finding_total = sum(len(category_records[key]) for key in _FINDING_KEYS)
    multi_category = sum(len(item["finding_categories"]) > 1 for item in unique_records)
    missing_qid_candidates = [
        item for item in unique_records
        if "accepted_missing_qid" in item["finding_categories"]
    ]
    missing_qid_postable = sum(
        item["missing_qid_local_review"]["currently_posting_candidate"]
        for item in missing_qid_candidates
    )
    missing_qid_local_counts = {
        "summary_available": sum(item["missing_qid_local_review"]["summary_available"] for item in missing_qid_candidates),
        "quotes_available": sum(item["missing_qid_local_review"]["quotes_available"] for item in missing_qid_candidates),
        "already_posted": sum(item["missing_qid_local_review"]["already_posted"] for item in missing_qid_candidates),
        "currently_posting_candidate": missing_qid_postable,
        "external_links_present": sum(bool(item["missing_qid_local_review"]["external_links_present"]) for item in missing_qid_candidates),
        "legacy_qid_evidence_present": sum(bool(item["missing_qid_local_review"]["legacy_qid_evidence"]) for item in missing_qid_candidates),
    }
    no_evidence_records = [
        item for item in unique_records
        if "wikidata_available_without_useful_life_evidence" in item["finding_categories"]
    ]
    no_evidence_side_statuses = {
        side: dict(Counter(
            "malformed_or_unsupported_retained_evidence"
            if item["life_evidence_diagnostics"][side]["classification"] == "malformed_or_unsupported_retained_evidence"
            else "no_retained_evidence"
            for item in no_evidence_records
        ))
        for side in ("birth", "death")
    }
    return {
        "report_schema_version": 1,
        "operation": "data_quality_exception_triage",
        "generated_at": generated_at,
        "canonical_database_sha256": canonical_database_sha256,
        "population": {"accepted_reviewed": len(accepted)},
        "accounting": {
            "finding_categories": len(_FINDING_KEYS),
            "total_category_findings": finding_total,
            "unique_affected_philosophers": len(unique_records),
            "appearing_in_multiple_categories": multi_category,
        },
        "severity_counts": {key: severity_counts[key] for key in sorted(severity_counts)},
        "recommended_action_counts": {key: action_counts[key] for key in sorted(action_counts)},
        "structured_legacy_conflict_groups": {key: conflict_groups[key] for key in sorted(conflict_groups)},
        "missing_qid_summary": {
            "count": len(missing_qid_candidates),
            "postable_despite_missing_qid": missing_qid_postable,
            "local_coverage_counts": missing_qid_local_counts,
            "records": missing_qid_candidates,
        },
        "wikidata_life_evidence_source_visibility": {
            "records_with_no_useful_life_evidence": len(no_evidence_records),
            "side_status_counts": no_evidence_side_statuses,
            "limitation": "The canonical snapshot does not retain raw absent P569/P570 property claims. A null structured field cannot distinguish a truly absent property from a non-value, unsupported, or otherwise unusable source claim unless a per-side malformed diagnostic is explicitly retained.",
        },
        "category_records": category_records,
        "reviewed_life_date_source_disagreements": base["data_quality_findings"]["reviewed_life_date_source_disagreements"],
        "unique_records": unique_records,
    }

