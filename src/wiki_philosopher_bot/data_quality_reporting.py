"""Read-only, deterministic quality and completeness reporting for the database.

This module deliberately has no network or persistence side effects.  It reads
the canonical records supplied by the caller and derives a whole-dataset audit
from the same predicates used by normal selection and outbox code.
"""

from collections import Counter
from datetime import date
import statistics

from wiki_philosopher_bot.database_schema import (
    EXTERNAL_LINK_KEYS,
    UNRESOLVED_POSTING_ATTEMPT_STATES,
    UNRESOLVED_RECENT_DEATH_NOTIFICATION_STATES,
    is_valid_external_link,
    latest_posting_attempt,
    posting_attempts,
    recent_death_notifications,
)
from wiki_philosopher_bot.presentation import has_definite_summary_life_date_conflict
from wiki_philosopher_bot.reviewed_life_dates import KEY, reviewed_disagreements
from wiki_philosopher_bot.utils import (
    has_current_usable_quotes,
    has_usable_posting_summary,
    has_unresolved_summary_life_date_conflict,
    is_posting_candidate,
    is_semantically_postable_philosopher,
    is_rejected_record,
)
from wiki_philosopher_bot.wikipedia_api import classify_wikidata_life_date


REPORT_SCHEMA_VERSION = 1
STRUCTURED_CATEGORIES = (
    "day", "month", "year", "approximate_year", "decade", "century",
    "millennium", "broader_than_millennium", "bounded_range", "unknown",
)
OUTBOX_STATES = ("pending", "sent", "failed", "unknown", "cancelled")


def _metric(count, denominator):
    """Return a stable count/percentage object for a population metric."""
    percentage = (100.0 * count / denominator) if denominator else 0.0
    # One decimal is enough for an audit while retaining useful small counts.
    return {"count": int(count), "percentage": round(percentage, 1), "of": int(denominator)}


def _is_present(value):
    return value is not None and value != ""


def _is_exact_date(value):
    if not isinstance(value, str) or not value:
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _signed_year(value):
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def death_year_precedes_birth_year(birth_year, death_year):
    """Whether signed chronological year values place death before birth.

    Wikidata's signed year representation orders BCE values numerically too:
    -200 (200 BCE) precedes -150 (150 BCE), and there is no BCE-specific
    comparison reversal.
    """
    birth = _signed_year(birth_year)
    death = _signed_year(death_year)
    return birth is not None and death is not None and death < birth


def _structured(evidence):
    return isinstance(evidence, dict)


def _safe_qid(entry):
    wikidata = entry.get("wikidata") if isinstance(entry, dict) else None
    qid = wikidata.get("qid") if isinstance(wikidata, dict) else None
    return qid if isinstance(qid, str) and qid.strip() else None


def _is_rejected_semantic(entry):
    """Use the canonical evaluation decision for the rejected population."""
    evaluation = entry.get("evaluation") if isinstance(entry, dict) else None
    if isinstance(evaluation, dict) and evaluation.get("status") in ("accepted", "rejected"):
        return evaluation.get("status") == "rejected"
    return is_rejected_record(entry)


def _entry_ref(entry, **extra):
    result = {"title": entry.get("title"), "qid": _safe_qid(entry)}
    result.update(extra)
    return result


def _range_bounds(evidence):
    qualifiers = evidence.get("qualifiers") if isinstance(evidence, dict) else None
    if not isinstance(qualifiers, dict):
        return None
    result = {}
    for prop, label in (("P1319", "earliest"), ("P1326", "latest")):
        value = qualifiers.get(prop)
        if isinstance(value, dict):
            year = value.get("year")
            if isinstance(year, int) and not isinstance(year, bool):
                result[label] = year
    return result or None


def _life_date_sections(entries):
    sections = {
        "legacy_years": {},
        "exact_dates": {},
        "structured_evidence": {},
        "precision_categories": {
            "birth": {category: 0 for category in STRUCTURED_CATEGORIES},
            "death": {category: 0 for category in STRUCTURED_CATEGORIES},
        },
    }
    presence_flags = {"legacy_years": {}, "exact_dates": {}, "structured_evidence": {}}
    for side in ("birth", "death"):
        year_values = []
        date_values = []
        evidence_values = []
        for entry in entries:
            wikidata = entry.get("wikidata") or {}
            year_values.append(_signed_year(wikidata.get(side + "_year")))
            date_values.append(_is_exact_date(wikidata.get(side + "_date")))
            evidence = wikidata.get(side + "_time")
            evidence_values.append(_structured(evidence))
            if _structured(evidence):
                category = classify_wikidata_life_date(evidence)
                if category not in STRUCTURED_CATEGORIES:
                    category = "unknown"
                sections["precision_categories"][side][category] += 1
        present_years = sum(value is not None for value in year_values)
        present_dates = sum(date_values)
        present_evidence = sum(evidence_values)
        presence_flags["legacy_years"][side] = [value is not None for value in year_values]
        presence_flags["exact_dates"][side] = list(date_values)
        presence_flags["structured_evidence"][side] = list(evidence_values)
        sections["legacy_years"][side] = {
            "present": _metric(present_years, len(entries)),
            "absent": _metric(len(entries) - present_years, len(entries)),
        }
        sections["exact_dates"][side] = {
            "present": _metric(present_dates, len(entries)),
            "absent": _metric(len(entries) - present_dates, len(entries)),
        }
        sections["structured_evidence"][side] = {
            "present": _metric(present_evidence, len(entries)),
            "absent": _metric(len(entries) - present_evidence, len(entries)),
        }
    for key in ("legacy_years", "exact_dates", "structured_evidence"):
        birth_flags = presence_flags[key]["birth"]
        death_flags = presence_flags[key]["death"]
        both = sum(birth and death for birth, death in zip(birth_flags, death_flags))
        neither = sum(not birth and not death for birth, death in zip(birth_flags, death_flags))
        sections[key]["both"] = {"count": both, "percentage": round(100.0 * both / len(entries), 1) if entries else 0.0, "of": len(entries)}
        sections[key]["neither"] = {"count": neither, "percentage": round(100.0 * neither / len(entries), 1) if entries else 0.0, "of": len(entries)}
    return sections


def _quote_section(entries):
    state_counts = Counter()
    categories = Counter()
    usable_counts = []
    usable_total = 0
    for entry in entries:
        quotes = entry.get("quotes") or {}
        status = quotes.get("status", "unknown")
        state_counts[status] += 1
        items = quotes.get("items") if isinstance(quotes.get("items"), list) else []
        if status == "available" and has_current_usable_quotes(entry):
            categories["available_with_usable_quotes"] += 1
            count = len(items)
            usable_counts.append(count)
            usable_total += count
        elif status == "available":
            if items:
                categories["available_nonempty_not_currently_usable"] += 1
            else:
                categories["available_empty"] += 1
        elif status in ("not_found", "failed", "unknown"):
            categories[status] += 1
        else:
            categories["unknown"] += 1
    return {
        "state_counts": {key: state_counts[key] for key in sorted(state_counts)},
        "categories": {key: categories[key] for key in (
            "available_with_usable_quotes", "available_empty",
            "available_nonempty_not_currently_usable", "not_found", "failed", "unknown"
        )},
        "philosophers_with_usable_quotes": len(usable_counts),
        "total_usable_quotes": usable_total,
        "median_quotes_per_philosopher_with_quotes": (
            statistics.median(usable_counts) if usable_counts else None
        ),
    }


def _external_link_section(entries):
    result = {}
    for key in EXTERNAL_LINK_KEYS:
        count = sum(
            is_valid_external_link(key, (entry.get("external_links") or {}).get(key))
            and bool((entry.get("external_links") or {}).get(key))
            for entry in entries
        )
        result[key] = _metric(count, len(entries))
    count = sum(
        any(
            is_valid_external_link(key, (entry.get("external_links") or {}).get(key))
            and bool((entry.get("external_links") or {}).get(key))
            for key in EXTERNAL_LINK_KEYS
        )
        for entry in entries
    )
    result["at_least_one_external_source"] = _metric(count, len(entries))
    return result


def _outbox_section(database):
    normal = Counter()
    recent = Counter()
    normal_unresolved = []
    recent_unresolved = []
    for title in sorted(database):
        entry = database[title]
        for attempt in posting_attempts(entry):
            state = attempt.get("state") if isinstance(attempt, dict) else None
            if state in OUTBOX_STATES:
                normal[state] += 1
            if state in UNRESOLVED_POSTING_ATTEMPT_STATES:
                normal_unresolved.append({
                    "attempt_id": attempt.get("attempt_id"), "title": title, "state": state,
                })
        for notification in recent_death_notifications(entry):
            state = notification.get("state") if isinstance(notification, dict) else None
            if state in OUTBOX_STATES:
                recent[state] += 1
            if state in UNRESOLVED_RECENT_DEATH_NOTIFICATION_STATES:
                recent_unresolved.append({
                    "notification_id": notification.get("notification_id"), "title": title, "state": state,
                })
    return {
        "normal_philosopher_post_attempts": {state: normal[state] for state in OUTBOX_STATES},
        "recent_death_notifications": {state: recent[state] for state in OUTBOX_STATES},
        "unresolved": {
            "normal_philosopher_posts": sorted(normal_unresolved, key=lambda x: (x["title"], x["attempt_id"] or "")),
            "recent_deaths": sorted(recent_unresolved, key=lambda x: (x["title"], x["notification_id"] or "")),
        },
    }


def quality_findings_for_accepted_entries(entries):
    """Run the Phase 10A checks on the supplied accepted records only."""
    findings = {
        "death_before_birth_year": [],
        "equal_birth_death_year": [],
        "positive_ce_apparent_lifespan_le_10": [],
        "exact_date_chronology_impossible": [],
        "exact_date_year_disagrees_stored_year": [],
        "structured_year_disagrees_legacy_year": [],
        "reviewed_life_date_source_disagreements": [],
        "identical_or_overlapping_bounded_ranges": [],
        "accepted_missing_qid": [],
        "wikidata_available_without_useful_life_evidence": [],
        "summary_life_date_conflict": [],
    }
    for entry in sorted(entries, key=lambda value: value.get("title", "")):
        wikidata = entry.get("wikidata") or {}
        title_ref = _entry_ref(entry)
        for disagreement in reviewed_disagreements(wikidata):
            findings["reviewed_life_date_source_disagreements"].append(dict(title_ref, **disagreement))
        birth_year = _signed_year(wikidata.get("birth_year"))
        death_year = _signed_year(wikidata.get("death_year"))
        if birth_year is not None and death_year is not None:
            if death_year_precedes_birth_year(birth_year, death_year):
                findings["death_before_birth_year"].append(dict(title_ref, birth_year=birth_year, death_year=death_year))
            if death_year == birth_year:
                findings["equal_birth_death_year"].append(dict(title_ref, year=birth_year))
            if birth_year > 0 and death_year > 0 and 0 <= death_year - birth_year <= 10:
                findings["positive_ce_apparent_lifespan_le_10"].append(dict(title_ref, birth_year=birth_year, death_year=death_year))
        birth_date = wikidata.get("birth_date")
        death_date = wikidata.get("death_date")
        if _is_exact_date(birth_date) and _is_exact_date(death_date) and birth_date > death_date:
            findings["exact_date_chronology_impossible"].append(dict(title_ref, birth_date=birth_date, death_date=death_date))
        for side in ("birth", "death"):
            exact = wikidata.get(side + "_date")
            year = _signed_year(wikidata.get(side + "_year"))
            if _is_exact_date(exact) and year is not None:
                try:
                    exact_year = int(exact[:4])
                except (TypeError, ValueError):
                    exact_year = None
                if exact_year is not None and exact_year != year:
                    findings["exact_date_year_disagrees_stored_year"].append(dict(title_ref, property=side, stored_year=year, exact_date=exact))
            evidence = wikidata.get(side + "_time")
            selected_year = evidence.get("year") if isinstance(evidence, dict) else None
            if (side + "_year" not in wikidata.get(KEY, {}) and isinstance(selected_year, int)
                    and year is not None and selected_year != year):
                findings["structured_year_disagrees_legacy_year"].append(dict(title_ref, property=side, legacy_year=year, selected_year=selected_year, precision_kind=evidence.get("precision_kind")))
        birth_evidence = wikidata.get("birth_time")
        death_evidence = wikidata.get("death_time")
        if classify_wikidata_life_date(birth_evidence) == "bounded_range" and classify_wikidata_life_date(death_evidence) == "bounded_range":
            b = _range_bounds(birth_evidence) or {}
            d = _range_bounds(death_evidence) or {}
            if b and d and (b == d or max(b.get("earliest", -10**9), d.get("earliest", -10**9)) <= min(b.get("latest", 10**9), d.get("latest", 10**9))):
                findings["identical_or_overlapping_bounded_ranges"].append(dict(title_ref, birth=b, death=d, relation="identical" if b == d else "overlapping"))
        if not _safe_qid(entry):
            findings["accepted_missing_qid"].append(title_ref)
        if wikidata.get("status") == "available" and not any(
            _is_present(wikidata.get(field)) for field in (
                "birth_year", "death_year", "birth_date", "death_date", "birth_time", "death_time"
            )
        ):
            findings["wikidata_available_without_useful_life_evidence"].append(title_ref)
        if has_definite_summary_life_date_conflict(entry):
            findings["summary_life_date_conflict"].append(title_ref)
    return {key: {"count": len(value), "records": value} for key, value in findings.items()}


def _recent_death_section(entries):
    exact = year_only = none = 0
    notifications = Counter()
    records = []
    for entry in entries:
        wikidata = entry.get("wikidata") or {}
        if _is_exact_date(wikidata.get("death_date")):
            category = "exact_death_date"
            exact += 1
        elif _signed_year(wikidata.get("death_year")) is not None:
            category = "year_only_death"
            year_only += 1
        else:
            category = "no_death_information"
            none += 1
        history = recent_death_notifications(entry)
        for item in history:
            if item.get("state") in OUTBOX_STATES:
                notifications[item["state"]] += 1
        records.append({"title": entry.get("title"), "qid": _safe_qid(entry), "death_information": category, "notification_count": len(history)})
    return {
        "death_information": {
            "exact_death_date": _metric(exact, len(entries)),
            "year_only_death": _metric(year_only, len(entries)),
            "no_death_information": _metric(none, len(entries)),
        },
        "notification_history_state_counts": {state: notifications[state] for state in OUTBOX_STATES},
        "records": records,
    }


def build_data_quality_report(database, canonical_database_sha256=None, generated_at=None):
    """Build the complete report from an already-loaded database mapping."""
    if not isinstance(database, dict):
        raise TypeError("database must be a mapping")
    all_entries = [database[title] for title in sorted(database)]
    accepted = [entry for entry in all_entries if is_semantically_postable_philosopher(entry)]
    rejected = [entry for entry in all_entries if _is_rejected_semantic(entry)]
    other_count = len(all_entries) - len(accepted) - len(rejected)
    accepted_count = len(accepted)
    summary_usable = sum(has_usable_posting_summary(entry) for entry in accepted)
    qid_present = sum(_safe_qid(entry) is not None for entry in accepted)
    wikidata_status = Counter(
        status if status in ("available", "unavailable") else "unknown"
        for status in ((entry.get("wikidata") or {}).get("status", "unknown") for entry in accepted)
    )
    posting_candidates = sum(is_posting_candidate(entry) for entry in accepted)
    posted = sum((entry.get("posting") or {}).get("has_been_posted") is True for entry in accepted)
    unposted = accepted_count - posted
    quarantined = sum(
        bool(latest_posting_attempt(entry) and latest_posting_attempt(entry).get("state") in UNRESOLVED_POSTING_ATTEMPT_STATES)
        for entry in accepted
    )
    not_postable_reasons = Counter()
    unposted_not_postable_titles = set()
    for entry in accepted:
        if not is_posting_candidate(entry) and (entry.get("posting") or {}).get("has_been_posted") is not True:
            unposted_not_postable_titles.add(entry.get("title"))
            if not has_usable_posting_summary(entry):
                not_postable_reasons["missing_usable_summary"] += 1
            if has_unresolved_summary_life_date_conflict(entry):
                not_postable_reasons["summary_life_date_conflict"] += 1
            if latest_posting_attempt(entry) and latest_posting_attempt(entry).get("state") in UNRESOLVED_POSTING_ATTEMPT_STATES:
                not_postable_reasons["unresolved_normal_post_attempt"] += 1
    unposted_not_postable_count = len(unposted_not_postable_titles)
    life_date_sections = _life_date_sections(accepted)
    report = {
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "generated_at": generated_at,
        "canonical_database_sha256": canonical_database_sha256,
        "population": {
            "all_canonical_records": {"count": len(all_entries), "percentage": 100.0, "of": len(all_entries)},
            "semantically_accepted": _metric(accepted_count, len(all_entries)),
            "rejected": _metric(len(rejected), len(all_entries)),
            "other_or_unprocessed": _metric(other_count, len(all_entries)),
        },
        "summaries": {
            "accepted": {
                "usable": _metric(summary_usable, accepted_count),
                "missing_or_unusable": _metric(accepted_count - summary_usable, accepted_count),
            }
        },
        "wikidata": {
            "qid_present": _metric(qid_present, accepted_count),
            "qid_missing": _metric(accepted_count - qid_present, accepted_count),
            "status": {key: _metric(wikidata_status[key], accepted_count) for key in ("available", "unavailable", "unknown")},
        },
        "life_dates": life_date_sections,
        "structured_life_evidence": {
            "coverage": life_date_sections["structured_evidence"],
            "precision_categories": life_date_sections["precision_categories"],
            "precision_category_metrics": {
                side: {
                    category: _metric(
                        life_date_sections["precision_categories"][side][category],
                        accepted_count,
                    )
                    for category in STRUCTURED_CATEGORIES
                }
                for side in ("birth", "death")
            },
        },
        "quotes": _quote_section(accepted),
        "external_links": _external_link_section(accepted),
        "posting_readiness": {
            "semantically_accepted": accepted_count,
            "usable_summary": summary_usable,
            "currently_normal_posting_candidate": posting_candidates,
            "already_posted": posted,
            "unposted": unposted,
            "quarantined_by_unresolved_normal_post_attempt": quarantined,
            "unposted_but_not_currently_postable": unposted_not_postable_count,
            "unposted_but_not_currently_postable_by_reason": dict(sorted(not_postable_reasons.items())),
        },
        "outbox_health": _outbox_section(database),
        "data_quality_findings": quality_findings_for_accepted_entries(accepted),
        "recent_death_readiness": _recent_death_section(accepted),
    }
    return report


# Descriptive aliases make the pure builder convenient for maintenance callers
# without introducing a second reporting implementation.
generate_data_quality_report = build_data_quality_report
build_report = build_data_quality_report

