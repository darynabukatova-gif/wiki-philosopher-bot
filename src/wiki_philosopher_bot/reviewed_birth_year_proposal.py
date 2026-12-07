"""Phase 10A.3: preview three operator-reviewed changes; never apply them."""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from typing import Optional

from wiki_philosopher_bot.data_quality_reporting import quality_findings_for_accepted_entries
from wiki_philosopher_bot.database_schema import posting_attempts
from wiki_philosopher_bot.life_date_presentation import format_life_dates_coarse_disambiguated
from wiki_philosopher_bot.presentation import (
    has_definite_summary_life_date_conflict,
    summary_leading_life_year_range,
)
from wiki_philosopher_bot.utils import is_posting_candidate, is_semantically_postable_philosopher
from wiki_philosopher_bot.wikipedia_api import classify_wikidata_life_date


@dataclass(frozen=True)
class ReviewedBirth:
    qid: str
    old: int
    proposed: int
    birth_precision: str
    authority: str
    statement: str
    death_year: Optional[int] = None
    birth_day: Optional[str] = None
    death_day: Optional[str] = None


# Human-supplied review, not live lookups. Days are evidence, not proposed edits.
REVIEWED = (
    ReviewedBirth("Q28033742", 1930, 1926, "day", "Balliol College",
                  "Alan Montefiore, 1926–2024.", death_year=2024),
    ReviewedBirth("Q2848226", 1920, 1919, "day", "Bibliothèque nationale de France",
                  "Born 1919-05-23; died 1989-10-21.", death_year=1989,
                  birth_day="1919-05-23", death_day="1989-10-21"),
    ReviewedBirth("Q708836", 2000, 1950, "year", "OCLC/WorldCat",
                  "Authority entity gives birth year 1950; operator also verified 1950 on Wikidata."),
)


def _findings(record):
    results = quality_findings_for_accepted_entries([record])
    return sorted(key for key, finding in results.items() if finding["count"])


def _evidence_holds(review, wikidata, display):
    reasons = []
    birth = wikidata.get("birth_time") or {}
    if (birth.get("year") != review.proposed
            or classify_wikidata_life_date(birth) != review.birth_precision):
        reasons.append("Retained P569 does not support the reviewed birth year and precision.")
    if not display["birth"]["displayable"]:
        reasons.append("The production formatter still suppresses the proposed birth year.")
    if review.death_year is not None and wikidata.get("death_year") != review.death_year:
        reasons.append("The stored death year does not match the operator's reviewed lifespan.")
    for side, reviewed_day in (("birth", review.birth_day), ("death", review.death_day)):
        if reviewed_day is None:
            continue
        claim = wikidata.get(side + "_time") or {}
        if (classify_wikidata_life_date(claim) != "day"
                or claim.get("calendar_model") != "http://www.wikidata.org/entity/Q1985727"
                or claim.get("raw_time") != "+" + reviewed_day + "T00:00:00Z"):
            reasons.append("Retained {} claim does not confirm the reviewed Gregorian day.".format(side))
        stored = wikidata.get(side + "_date")
        if stored is not None and stored != reviewed_day:
            reasons.append("Stored exact {} date differs from the reviewed day.".format(side))
    return reasons


def _preview(record, review):
    wikidata = record["wikidata"]
    hypothetical = deepcopy(record)
    hypothetical["wikidata"]["birth_year"] = review.proposed  # Only hypothetical edit.
    before, after = _findings(record), _findings(hypothetical)
    display = format_life_dates_coarse_disambiguated(hypothetical)
    summary_before = has_definite_summary_life_date_conflict(record)
    summary_after = has_definite_summary_life_date_conflict(hypothetical)
    holds = _evidence_holds(review, wikidata, display)
    other_findings = sorted(set(after) - {"summary_life_date_conflict"})
    if other_findings:
        holds.append("Unresolved quality findings: " + ", ".join(other_findings) + ".")
    if holds:
        readiness, reason = "HOLD_OTHER_REASON", " ".join(holds)
    elif summary_after:
        readiness, reason = "HOLD_SUMMARY_CONFLICT", "The unchanged summary contradicts the proposed heading."
    else:
        readiness, reason = "READY_TO_APPLY", "Reviewed evidence agrees; no local quality finding remains."
    posted = record["posting"]["has_been_posted"]
    attempts = posting_attempts(record)
    return {
        "title": record["title"], "qid": review.qid,
        "operator_review": {"authority": review.authority, "statement": review.statement},
        "current_values": {"wikidata.birth_year": review.old},
        "proposed_values": {"wikidata.birth_year": review.proposed},
        "unchanged_values": {key: wikidata.get(key) for key in ("death_year", "birth_date", "death_date")},
        "structured_evidence": {key: deepcopy(wikidata.get(key)) for key in ("birth_time", "death_time")},
        "current_suffix": format_life_dates_coarse_disambiguated(record)["text"],
        "proposed_suffix": display["text"],
        "summary_check": {
            "summary_conflict_before": summary_before,
            "summary_conflict_after_proposed_correction": summary_after,
            "recognized_leading_year_range": summary_leading_life_year_range(record),
            "fragment": record["summary"]["text"][:120] if summary_before or summary_after else None,
        },
        "posting_state": {
            "already_posted": posted, "has_frozen_normal_post_attempt": bool(attempts),
            "frozen_attempt_count": len(attempts), "unposted_candidate": is_posting_candidate(record),
            "historical_message_note": "A correction would not change the historical Telegram message." if posted else None,
        },
        "findings_before": before, "findings_after": after,
        "readiness": readiness, "readiness_reason": reason,
    }


def build_reviewed_proposal(database):
    """All-or-nothing identity/state checks, including duplicates among rejected records."""
    matches = {review.qid: [] for review in REVIEWED}
    for record in database.values():
        qid = record["wikidata"].get("qid")
        if qid in matches:
            matches[qid].append(record)
    for review in REVIEWED:
        records = matches[review.qid]
        if len(records) != 1:
            raise ValueError("{}: expected exactly one record, found {}".format(review.qid, len(records)))
        record = records[0]
        if not is_semantically_postable_philosopher(record):
            raise ValueError("{}: target is not accepted".format(review.qid))
        if record["wikidata"].get("birth_year") != review.old:
            raise ValueError("{}: expected current birth_year {}".format(review.qid, review.old))

    proposals = [_preview(matches[r.qid][0], r) for r in REVIEWED]
    counts = Counter(item["readiness"] for item in proposals)
    return {
        "report_schema_version": 1, "operation": "reviewed_birth_year_proposal", "applied": False,
        "source_basis": "External evidence supplied by the operator; no sources fetched during this dry-run.",
        "summary_check_scope": "Existing definite leading Wikipedia life-year range check; not a general prose parser.",
        "proposed_corrections": proposals,
        "aggregate": {
            "total": len(proposals),
            "by_readiness": {key: counts[key] for key in ("READY_TO_APPLY", "HOLD_SUMMARY_CONFLICT", "HOLD_OTHER_REASON")},
        },
    }
