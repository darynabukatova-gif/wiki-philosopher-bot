"""CLI for a narrow read-only Phase 10A.2 exception dossier."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from wiki_philosopher_bot.cache import database_file_sha256, load_database
from wiki_philosopher_bot.config import CANONICAL_DATA_FOLDER, DATABASE_FILE
from wiki_philosopher_bot.data_quality_targeted_verification import build_targeted_verification


DEFAULT_REPORT_DIRECTORY = Path("reports/data-quality")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Create read-only verification dossiers for the Phase 10A.1 target records."
    )
    parser.add_argument("--data-folder", default=CANONICAL_DATA_FOLDER)
    parser.add_argument("--json", dest="json_path", help="explicit JSON output path")
    return parser.parse_args(argv)


def _output_path(value):
    if value:
        return Path(value)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    return DEFAULT_REPORT_DIRECTORY / ("targeted-verification-{}.json".format(timestamp))


def _write_json(path, report):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    temporary.replace(path)


def _print_summary(report, output_path):
    print("Targeted records: {} dossiers / {} requested".format(
        report["scope"]["dossiers_created"], report["scope"]["requested_targets"]
    ))
    print("Canonical database SHA-256 unchanged: {}".format(report["canonical_database_unchanged"]))
    print("\n{:<31} | {:<48} | {:<23} | {}".format("Title", "Issue", "Local evidence", "Next action"))
    print("-" * 148)
    for row in report["terminal_rows"]:
        print("{:<31} | {:<48} | {:<23} | {}".format(
            row["title"] or "",
            row["issue"][:48],
            row["local_evidence_strength"][:23],
            row["suggested_next_action"],
        ))
    for missing in report["scope"]["missing_targets"]:
        print("MISSING: {} (expected key {})".format(missing["requested_name"], missing["canonical_title"]))
    print("JSON report: {}".format(output_path))


def main(argv=None):
    args = parse_args(argv)
    before = database_file_sha256(DATABASE_FILE, args.data_folder)
    database = load_database(DATABASE_FILE, args.data_folder)
    generated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    report = build_targeted_verification(
        database,
        canonical_database_sha256=before,
        generated_at=generated_at,
    )
    after = database_file_sha256(DATABASE_FILE, args.data_folder)
    if before != after:
        raise RuntimeError("canonical database changed during read-only verification")
    report["canonical_database_sha256_after"] = after
    report["canonical_database_unchanged"] = True
    path = _output_path(args.json_path)
    _write_json(path, report)
    _print_summary(report, path)
    return 0 if not report["scope"]["missing_targets"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
