"""CLI for read-only detailed triage of Phase 10A quality findings."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from wiki_philosopher_bot.cache import database_file_sha256, load_database
from wiki_philosopher_bot.config import CANONICAL_DATA_FOLDER, DATABASE_FILE
from wiki_philosopher_bot.data_quality_triage import build_exception_triage


DEFAULT_JSON = Path("reports/data-quality/exception-triage.json")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Explain and triage Phase 10A canonical quality findings without mutation."
    )
    parser.add_argument("--data-folder", default=CANONICAL_DATA_FOLDER)
    parser.add_argument("--json", dest="json_path", default=str(DEFAULT_JSON))
    return parser.parse_args(argv)


def _write_json(path, report):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    temporary.replace(path)


def _print_summary(report, output_path):
    print("Unique affected philosophers: {}".format(report["accounting"]["unique_affected_philosophers"]))
    print("Category findings: {} across {} categories; multi-category records: {}".format(
        report["accounting"]["total_category_findings"],
        report["accounting"]["finding_categories"],
        report["accounting"]["appearing_in_multiple_categories"],
    ))
    print("Severity classes:")
    for label, count in report["severity_counts"].items():
        print("  {}: {}".format(label, count))
    print("Recommended actions:")
    for label, count in report["recommended_action_counts"].items():
        print("  {}: {}".format(label, count))
    print("Missing-QID accepted records currently posting candidates: {} / {}".format(
        report["missing_qid_summary"]["postable_despite_missing_qid"],
        report["missing_qid_summary"]["count"],
    ))
    print("JSON report: {}".format(output_path))


def main(argv=None):
    args = parse_args(argv)
    before = database_file_sha256(DATABASE_FILE, args.data_folder)
    database = load_database(DATABASE_FILE, args.data_folder)
    generated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    report = build_exception_triage(
        database,
        canonical_database_sha256=before,
        generated_at=generated_at,
    )
    after = database_file_sha256(DATABASE_FILE, args.data_folder)
    if before != after:
        raise RuntimeError("canonical database changed during read-only triage")
    report["canonical_database_sha256_after"] = after
    report["canonical_database_unchanged"] = True
    path = Path(args.json_path)
    _write_json(path, report)
    _print_summary(report, path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

