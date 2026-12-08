"""Apply only the two approved Phase 10A.4 birth years after a fresh operator git fetch."""

import argparse
from pathlib import Path

from wiki_philosopher_bot.cli.targeted_data_quality_verification import _write_json
from wiki_philosopher_bot.config import DATABASE_BACKUP_FOLDER
from wiki_philosopher_bot.reviewed_birth_year_correction import apply_reviewed_birth_years
from wiki_philosopher_bot.runtime import persistence_lock


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", required=True)
    parser.add_argument("--expected-sha", required=True, help="reviewed database.jsonl SHA-256")
    parser.add_argument("--backup-folder", default=DATABASE_BACKUP_FOLDER)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", required=True)
    args = parser.parse_args(argv)
    folder, output = Path(args.data_folder).resolve(), args.json.resolve()
    if folder == output or folder in output.parents or output.suffix != ".json":
        parser.error("Choose a JSON report outside the authoritative data repository")
    if output.exists():
        parser.error("Choose a new report path; existing operation evidence must not be overwritten")
    result = apply_reviewed_birth_years(
        folder, args.backup_folder, args.expected_sha, persistence_lock,
    )
    _write_json(output, result)
    print(result.get("error", "Both corrections applied and verified."))
    print("Operation report:", output)
    if result.get("manual_reconciliation_required"):
        print("Canonical data may have changed: inspect report and backup; do not rerun blindly.")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
