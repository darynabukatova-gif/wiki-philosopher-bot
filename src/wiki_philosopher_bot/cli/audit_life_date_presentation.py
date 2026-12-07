"""Read-only comparison of legacy and proposed Phase 9B.1 life-date suffixes."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from wiki_philosopher_bot.cache import load_database
from wiki_philosopher_bot.config import CANONICAL_DATA_FOLDER, DATABASE_FILE
from wiki_philosopher_bot.life_date_presentation import (
    format_life_dates, format_life_dates_coarse_candidate,
    format_life_dates_coarse_disambiguated,
)
from wiki_philosopher_bot.wikipedia_api import classify_wikidata_life_date
from wiki_philosopher_bot.presentation import format_life_years
from wiki_philosopher_bot.utils import is_semantically_postable_philosopher


def _sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for part in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(part)
    return digest.hexdigest()


def audit(database):
    entries = []
    for title in sorted(database):
        record = database[title]
        if not is_semantically_postable_philosopher(record):
            continue
        wikidata = record.get("wikidata", {})
        proposed = format_life_dates(record)
        candidate = format_life_dates_coarse_candidate(record)
        disambiguated = format_life_dates_coarse_disambiguated(record)
        current = format_life_years(wikidata.get("birth_year"), wikidata.get("death_year"))
        entries.append({"title": title, "qid": wikidata.get("qid"),
                        "legacy_birth_year": wikidata.get("birth_year"), "legacy_death_year": wikidata.get("death_year"),
                        "current_suffix": current, "phase_9b1_suffix": proposed["text"],
                        "phase_9b1a_suffix": candidate["text"],
                        "phase_9b1b_suffix": disambiguated["text"],
                        "birth": proposed["birth"], "death": proposed["death"],
                        "phase_9b1a_birth": candidate["birth"], "phase_9b1a_death": candidate["death"],
                        "phase_9b1b_birth": disambiguated["birth"], "phase_9b1b_death": disambiguated["death"],
                        "change_reasons": [x for x in (proposed["birth"].get("suppression_reason"), proposed["death"].get("suppression_reason")) if x]})
    suppressions = Counter(r for e in entries for r in e["change_reasons"])
    transition = {"birth": Counter(), "death": Counter()}
    structured_presence = Counter()
    for entry in entries:
        sides = [entry[side] for side in ("birth", "death")]
        structured_presence[(sides[0]["source"] == "structured", sides[1]["source"] == "structured")] += 1
        for side, decision in zip(("birth", "death"), sides):
            category = decision["structured_category"] or "no_structured_evidence"
            outcome = "displayed_approximate" if decision["approximate"] and decision["displayable"] else ("displayed_exact" if decision["displayable"] else "suppressed")
            transition[side][category + "->" + outcome] += 1
    for e in entries:
        for side in ("birth", "death"):
            evidence = database[e["title"]].get("wikidata", {}).get(side + "_time")
            category = classify_wikidata_life_date(evidence) if evidence else None
            if category in {"decade", "century", "millennium", "broader_than_millennium", "bounded_range"}:
                e.setdefault("coarse_evidence", []).append({"side": side, "selected_year": evidence.get("year"), "raw_time": evidence.get("raw_time"), "precision": evidence.get("precision"), "precision_kind": evidence.get("precision_kind"), "calendar_model": evidence.get("calendar_model"), "rank": evidence.get("rank"), "legacy_year": database[e["title"]].get("wikidata", {}).get(side + "_year"), "qualifiers": evidence.get("qualifiers"), "circa": evidence.get("qualifier_entity_ids", {}).get("P1480"), "phase_9b1_decision": e[side].get("suppression_reason")})
    def summary_for(key):
        return {"non_empty": sum(bool(e[key]) for e in entries), "changed_from_current": sum(e["current_suffix"] != e[key] for e in entries), "removed_entirely": sum(bool(e["current_suffix"]) and not e[key] for e in entries), "one_sided": sum(bool(e["current_suffix"]) and bool(e[key]) and e["current_suffix"] != e[key] for e in entries), "approximate": sum("c. " in e[key] for e in entries), "bounded_range": sum(bool("c. " in e[key] and e.get("coarse_evidence")) for e in entries)}
    return {"audit_schema_version": 3, "accepted_records_reviewed": len(entries), "entries": entries,
            "coarse_evidence": [dict(title=e["title"], qid=e["qid"], **item) for e in entries for item in e.get("coarse_evidence", [])],
            "summary": {"production": {"non_empty": sum(bool(e["current_suffix"]) for e in entries)}, "phase_9b1": summary_for("phase_9b1_suffix"), "phase_9b1a": summary_for("phase_9b1a_suffix"), "phase_9b1b": summary_for("phase_9b1b_suffix"),
                        "current_suffix_non_empty": sum(bool(e["current_suffix"]) for e in entries),
                        "phase_9b1_suffix_non_empty": sum(bool(e["phase_9b1_suffix"]) for e in entries),
                        "phase_9b1a_suffix_non_empty": sum(bool(e["phase_9b1a_suffix"]) for e in entries),
                        "changed_suffix": sum(e["current_suffix"] != e["phase_9b1_suffix"] for e in entries),
                        "phase_9b1a_changed_from_9b1": sum(e["phase_9b1_suffix"] != e["phase_9b1a_suffix"] for e in entries),
                        "phase_9b1b_changed_from_9b1a": sum(e["phase_9b1a_suffix"] != e["phase_9b1b_suffix"] for e in entries),
                        "phase_9b1b_labeled_two_sided": sum("born " in e["phase_9b1b_suffix"] and "; died " in e["phase_9b1b_suffix"] for e in entries),
                        "identical_or_overlapping_range_suppressions": sum(e["phase_9b1b_birth"].get("suppression_reason") == "overlapping_bounded_ranges" for e in entries),
                        "suppression_reasons": dict(sorted(suppressions.items())),
                        "suppression_reasons": dict(sorted(suppressions.items())),
                        "structured_display_used": sum(any(e[s]["source"] == "structured" and e[s]["displayable"] for s in ("birth", "death")) for e in entries),
                        "legacy_fallback_used": sum(any(e[s]["source"] == "legacy_fallback" and e[s]["displayable"] for s in ("birth", "death")) for e in entries),
                        "structured_presence": {"both": structured_presence[(True, True)], "birth_only": structured_presence[(True, False)], "death_only": structured_presence[(False, True)], "neither": structured_presence[(False, False)]},
                        "category_transitions": {side: dict(sorted(values.items())) for side, values in transition.items()}}}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read-only Phase 9B.1 life-date presentation audit.")
    parser.add_argument("--data-folder", default=CANONICAL_DATA_FOLDER)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    database_path = Path(args.data_folder) / DATABASE_FILE
    before = _sha(database_path)
    report = audit(load_database(DATABASE_FILE, args.data_folder))
    report["database_sha256_before"] = before
    report["database_sha256_after"] = _sha(database_path)
    output = Path(args.output); output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Saved audit: {}".format(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
