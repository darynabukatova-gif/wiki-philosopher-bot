"""CLI for the read-only Phase 10A.8c life-date display review."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from wiki_philosopher_bot.cache import database_file_sha256, load_database
from wiki_philosopher_bot.config import CANONICAL_DATA_FOLDER, DATABASE_FILE
from wiki_philosopher_bot.life_date_display_review import TARGETS, build_review
from wiki_philosopher_bot.life_date_verification import collect_wikimedia


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", default=CANONICAL_DATA_FOLDER)
    parser.add_argument("--json", dest="json_path", required=True, type=Path)
    parser.add_argument("--observations", type=Path, help="saved observations; avoids network requests")
    args = parser.parse_args(argv)
    output = args.json_path.resolve()
    folder = Path(args.data_folder).resolve()
    if folder in output.parents or output == folder:
        parser.error("report must be outside the canonical data folder")
    before = database_file_sha256(DATABASE_FILE, str(folder))
    database = load_database(DATABASE_FILE, str(folder))
    targets = {qid: next(entry for entry in database.values() if (entry.get("wikidata") or {}).get("qid") == qid) for _, qid in TARGETS}
    observations = None
    if args.observations:
        observations = json.loads(args.observations.read_text(encoding="utf-8"))
    else:
        observations = collect_wikimedia(targets)
    report = build_review(database, observations, datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), before, narrow=True)
    report["operation"] = "phase_10a8d_life_date_display_review"
    after = database_file_sha256(DATABASE_FILE, str(folder))
    if before != after:
        raise RuntimeError("canonical database changed during read-only review")
    report["canonical_database_sha256_after"] = after
    report["canonical_database_unchanged"] = True
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name("." + output.name + ".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(output)
    print("Accepted records: {}".format(report["scope"]["accepted_records"]))
    print("Affected records: {}".format(len(report["additional_affected_records"])))
    print("Proposed display changes: {}".format(report["aggregate"]["changed"]))
    for row in report["targets"]:
        print("{} | {} | {} -> {} | {}".format(row["title"], row["decision"], row["current_suffix"], row["proposed_suffix"], row["decision_reason"]))
    print("Canonical database unchanged: {}".format(before == after))
    print("Report: {}".format(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

