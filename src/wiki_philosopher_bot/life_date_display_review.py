"""Read-only Phase 10A.8c life-date display review.

This module deliberately produces proposals only.  It never mutates canonical
records and does not change the production formatter.
"""

from copy import deepcopy
import re

from wiki_philosopher_bot.data_quality_targeted_verification import _finding_categories
from wiki_philosopher_bot.life_date_presentation import format_life_dates_coarse_disambiguated, format_life_dates_for_production
from wiki_philosopher_bot.life_date_verification import collect_wikimedia, scan_dataset
from wiki_philosopher_bot.life_date_review_notes import DISPLAY_PREVIEWS, REVIEWS
from wiki_philosopher_bot.reviewed_life_dates import DISPLAY_KEY
from wiki_philosopher_bot.utils import is_posting_candidate, is_semantically_postable_philosopher
from wiki_philosopher_bot.wikipedia_api import classify_wikidata_life_date


REPORT_SCHEMA_VERSION = 1
TARGETS = (
    ("Gao You", "Q5521657"),
    ("William Dudgeon (philosopher)", "Q8008045"),
    ("Athenagoras of Athens", "Q309772"),
    ("Diogenes Laertius", "Q59138"),
)
_ACTIVITY = re.compile(r"\b(?:active|flourished|floruit|fl\.)\b", re.I)
_UNCERTAIN = re.compile(r"\b(?:little is (?:definitively )?known|uncertain|not known for certain|of whom little is known)\b", re.I)


def _year(value):
    return value if type(value) is int else None


def _evidence(evidence):
    if not isinstance(evidence, dict):
        return None
    qualifiers = evidence.get("qualifiers") if isinstance(evidence.get("qualifiers"), dict) else {}
    bounds = {}
    for prop, label in (("P1319", "earliest"), ("P1326", "latest")):
        item = qualifiers.get(prop)
        if isinstance(item, dict):
            bounds[label] = {key: item.get(key) for key in ("raw_time", "year", "precision", "precision_kind", "calendar_model") if item.get(key) is not None}
    return {
        "property": evidence.get("property"),
        "raw_time": evidence.get("raw_time"),
        "signed_year": evidence.get("year"),
        "precision": evidence.get("precision"),
        "precision_kind": evidence.get("precision_kind"),
        "semantic_category": classify_wikidata_life_date(evidence),
        "calendar_model": evidence.get("calendar_model"),
        "rank": evidence.get("rank"),
        "bounds": bounds or None,
        "circa": (evidence.get("qualifier_entity_ids") or {}).get("P1480"),
        "status": evidence.get("status"),
    }


def _summary(entry):
    return ((entry.get("summary") or {}).get("text") or "")


def _activity_match(entry):
    text = _summary(entry)
    years = (entry.get("wikidata") or {}).get("birth_year"), (entry.get("wikidata") or {}).get("death_year")
    if not all(type(value) is int for value in years) or not _ACTIVITY.search(text):
        return False
    return bool(re.search(r"\b(?:205|212)\b", text)) if years == (205, 212) else bool(
        re.search(r"\b{}\s*[-–—]\s*{}\b".format(*years), text)
    )


def _uncertain_fallback(entry):
    wd = entry.get("wikidata") or {}
    if not _UNCERTAIN.search(_summary(entry)):
        return False
    if isinstance(wd.get("birth_time"), dict) or isinstance(wd.get("death_time"), dict):
        return False
    return any(type(wd.get(side + "_year")) is int for side in ("birth", "death"))


def _summary_conflict(entry):
    findings = _finding_categories(entry)
    if "summary_life_date_conflict" in findings:
        return True
    # Keep the audit useful for abbreviated historical forms such as
    # ``1705/6–1743``; this is a review flag, never a date parser or correction.
    text = _summary(entry)
    label = entry.get("display_title") or entry.get("title") or ""
    pattern = r"^" + re.escape(label) + r"\s*\(([0-9]{3,4}(?:/[0-9]{1,2})?)\s*[–-]\s*([0-9]{3,4})\)"
    match = re.match(pattern, text)
    if not match:
        return False
    wd = entry.get("wikidata") or {}
    start = int(match.group(1).split("/", 1)[0])
    end = int(match.group(2))
    return (type(wd.get("birth_year")) is int and wd.get("birth_year") != start) or (type(wd.get("death_year")) is int and wd.get("death_year") != end)


def _candidate(entry, *, narrow=False):
    current = format_life_dates_coarse_disambiguated(entry)["text"]
    flags = []
    proposed = current
    decision = "NO_CHANGE"
    reason = "No narrowly supported display-only rule applies."
    qid = (entry.get("wikidata") or {}).get("qid")
    # These are reviewed audit decisions from Phase 10A.7, not production
    # exceptions.  Reuse the same pure formatter on an in-memory masked copy.
    if qid in DISPLAY_PREVIEWS:
        preview = deepcopy(entry)
        sources = [item[1] for item in REVIEWS.get(qid, (None, "", []))[2]]
        preview["wikidata"][DISPLAY_KEY] = {
            side: {"action": "suppress", "qid": qid,
                   "reason": "Phase 10A.8d reviewed display safeguard: " + REVIEWS[qid][1],
                   "source_urls": sources,
                   "reviewed_at": "2026-12-26T00:00:00Z"}
            for side in DISPLAY_PREVIEWS[qid]
        }
        proposed = format_life_dates_coarse_disambiguated(preview)["text"]
        flags.append("reviewed_display_suppression")
        decision = "REVIEWED_SOURCE_SAFETY_PREVIEW"
        reason = REVIEWS.get(qid, (None, "No review note", []))[1]
        return {"current": current, "proposed": proposed, "changed": current != proposed,
                "decision": decision, "reason": reason, "flags": flags}
    if narrow:
        return {"current": current, "proposed": current, "changed": False,
                "decision": "NO_CHANGE", "reason": "No explicit Phase 10A.8d override applies.",
                "flags": flags}
    if _activity_match(entry):
        flags.append("activity_period_matches_lifespan")
        proposed = ""
        decision = "SUPPRESS_ACTIVITY_PERIOD"
        reason = "The leading/source wording describes activity rather than a lifespan; do not present it as birth/death dates."
    elif _uncertain_fallback(entry):
        flags.append("uncertain_legacy_fallback")
        proposed = ""
        decision = "SUPPRESS_UNCERTAIN_FALLBACK"
        reason = "Only legacy fallback years are retained and the summary explicitly says the life dates are uncertain."
    elif _summary_conflict(entry):
        flags.append("summary_display_conflict")
        decision = "HOLD_SUMMARY_CONFLICT"
        reason = "The summary and structured/canonical dates disagree; no display rewrite is proposed without source review."
    return {
        "current": current,
        "proposed": proposed,
        "changed": current != proposed,
        "decision": decision,
        "reason": reason,
        "flags": flags,
    }


def _observation_summary(observed):
    if not isinstance(observed, dict):
        return None
    wd = observed.get("wikidata") if isinstance(observed.get("wikidata"), dict) else {}
    wiki = observed.get("english_wikipedia") if isinstance(observed.get("english_wikipedia"), dict) else {}
    selected = wd.get("selected") if isinstance(wd.get("selected"), dict) else {}
    claims = {}
    for prop, detail in (wd.get("claims") or {}).items():
        if not isinstance(detail, dict):
            continue
        compact = []
        for claim in detail.get("claims", []):
            if not isinstance(claim, dict):
                continue
            parsed = claim.get("parsed_evidence") if isinstance(claim.get("parsed_evidence"), dict) else None
            compact.append({"id": claim.get("id"), "rank": claim.get("rank"), "snaktype": (claim.get("mainsnak") or {}).get("snaktype"), "parsed_evidence": _evidence(parsed) if parsed else None, "has_references": bool(claim.get("references")), "has_qualifiers": bool(claim.get("qualifiers"))})
        claims[prop] = {"status": detail.get("status"), "claims": compact}
    return {
        "retrieved_at": wd.get("retrieved_at") or wiki.get("retrieved_at"),
        "wikidata_status": wd.get("status"),
        "wikidata_url": wd.get("url"),
        "selected": {side: _evidence(selected.get(side + "_time")) for side in ("birth", "death")},
        "claims": claims,
        "wikipedia": {key: wiki.get(key) for key in ("status", "title", "qid", "url", "retrieved_at", "introduction", "reason") if wiki.get(key) is not None},
    }


def _target_row(entry, observed=None, *, narrow=False):
    wd = entry.get("wikidata") or {}
    posting = entry.get("posting") or {}
    attempts = posting.get("attempts") or posting.get("posting_attempts") or []
    if not isinstance(attempts, list):
        attempts = []
    current = _candidate(entry, narrow=narrow)
    row = {
        "title": entry.get("title"),
        "qid": wd.get("qid"),
        "legacy": {key: wd.get(key) for key in ("birth_year", "death_year", "birth_date", "death_date")},
        "reviewed_life_dates": deepcopy(wd.get("reviewed_life_dates")),
        "reviewed_life_date_display": deepcopy(wd.get(DISPLAY_KEY)),
        "structured_evidence": {side: _evidence(wd.get(side + "_time")) for side in ("birth", "death")},
        "summary": _summary(entry),
        "current_suffix": current["current"],
        "proposed_suffix": current["proposed"],
        "implemented_production_suffix": format_life_dates_for_production(entry)["text"],
        "decision": current["decision"],
        "decision_reason": current["reason"],
        "reviewed_source_urls": [item[1] for item in REVIEWS.get(wd.get("qid"), (None, "", []))[2]],
        "posting": {
            "candidate": is_posting_candidate(entry),
            "has_been_posted": posting.get("has_been_posted") is True,
            "attempts": [{key: attempt.get(key) for key in ("attempt_id", "state", "telegram_message_id")} for attempt in attempts if isinstance(attempt, dict)],
        },
        "prior_findings": _finding_categories(entry),
        "source_observation": _observation_summary(observed),
    }
    return row


def build_review(database, observations=None, generated_at=None, canonical_database_sha256=None, *, narrow=False):
    accepted = sorted((entry for entry in database.values() if is_semantically_postable_philosopher(entry)), key=lambda item: item.get("title", ""))
    by_qid = {entry.get("wikidata", {}).get("qid"): entry for entry in accepted}
    target_rows = []
    missing = []
    for title, qid in TARGETS:
        entry = by_qid.get(qid)
        if entry is None:
            missing.append({"title": title, "qid": qid})
        else:
            target_rows.append(_target_row(entry, (observations or {}).get(qid), narrow=narrow))
    all_rows = [_candidate(entry, narrow=narrow) for entry in accepted]
    affected = []
    for entry, candidate in zip(accepted, all_rows):
        if candidate["changed"] or candidate["flags"]:
            affected.append({"title": entry.get("title"), "qid": entry.get("wikidata", {}).get("qid"), **candidate})
    counts = {
        "accepted": len(accepted),
        "current_non_empty": sum(bool(_candidate(entry)["current"]) for entry in accepted),
        "proposed_non_empty": sum(bool(candidate["proposed"]) for candidate in all_rows),
        "changed": sum(candidate["changed"] for candidate in all_rows),
        "suppressed_activity": sum(candidate["decision"] == "SUPPRESS_ACTIVITY_PERIOD" for candidate in all_rows),
        "suppressed_uncertain_fallback": sum(candidate["decision"] == "SUPPRESS_UNCERTAIN_FALLBACK" for candidate in all_rows),
        "reviewed_source_safety_preview": sum(candidate["decision"] == "REVIEWED_SOURCE_SAFETY_PREVIEW" for candidate in all_rows),
        "held_summary_conflict": sum(candidate["decision"] == "HOLD_SUMMARY_CONFLICT" for candidate in all_rows),
        "no_change": sum(candidate["decision"] == "NO_CHANGE" for candidate in all_rows),
    }
    return {
        "report_schema_version": REPORT_SCHEMA_VERSION,
        "operation": "life_date_display_review",
        "read_only": True,
        "network_used": observations is not None,
        "generated_at": generated_at,
        "canonical_database_sha256": canonical_database_sha256,
        "scope": {"accepted_records": len(accepted), "targets": len(TARGETS), "missing_targets": missing},
        "targets": target_rows,
        "additional_affected_records": sorted(affected, key=lambda row: (row.get("title") or "", row.get("qid") or "")),
        "dataset_risk_inventory": scan_dataset(database),
        "aggregate": counts,
        "rules": {
            "activity_period": "suppress only when explicit activity wording matches the displayed pair; no global suppression is enabled",
            "uncertain_fallback": "suppress only legacy-fallback dates with explicit local uncertainty wording",
            "summary_conflict": "hold for review; do not rewrite or suppress automatically",
        },
        "limitations": [
            "Local summaries and retained structured evidence are diagnostic, not authority for historical correction.",
            "No floruit, publication date, range, or summary prose is converted into a precise lifespan.",
            "Proposals are in-memory audit results only and do not alter Telegram presentation.",
        ],
    }
