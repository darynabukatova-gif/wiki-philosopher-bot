"""Read-only comparison of legacy and proposed Phase 9B.1 life-date suffixes."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from wiki_philosopher_bot.cache import load_database
from wiki_philosopher_bot.config import CANONICAL_DATA_FOLDER, DATABASE_FILE
from wiki_philosopher_bot.life_date_presentation import format_life_dates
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
        current = format_life_years(wikidata.get("birth_year"), wikidata.get("death_year"))
        entries.append({"title": title, "qid": wikidata.get("qid"),
                        "legacy_birth_year": wikidata.get("birth_year"), "legacy_death_year": wikidata.get("death_year"),
                        "current_suffix": current, "proposed_suffix": proposed["text"],
                        "birth": proposed["birth"], "death": proposed["death"],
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
    return {"audit_schema_version": 1, "accepted_records_reviewed": len(entries), "entries": entries,
            "summary": {"current_suffix_non_empty": sum(bool(e["current_suffix"]) for e in entries),
                        "proposed_suffix_non_empty": sum(bool(e["proposed_suffix"]) for e in entries),
                        "changed_suffix": sum(e["current_suffix"] != e["proposed_suffix"] for e in entries),
                        "suffix_removed_entirely": sum(bool(e["current_suffix"]) and not e["proposed_suffix"] for e in entries),
                        "one_side_removed": sum(bool(e["current_suffix"]) and bool(e["proposed_suffix"]) and e["current_suffix"] != e["proposed_suffix"] for e in entries),
                        "approximate_marker_introduced": sum("c. " in e["proposed_suffix"] and "c. " not in e["current_suffix"] for e in entries),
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
