"""Guarded Phase 10A.6 correction; only André Malet's birth_year may change."""

import argparse
from pathlib import Path

from wiki_philosopher_bot.andre_malet_correction import apply_andre_malet_correction
from wiki_philosopher_bot.cli.targeted_data_quality_verification import _write_json
from wiki_philosopher_bot.config import DATABASE_BACKUP_FOLDER
from wiki_philosopher_bot.runtime import persistence_lock


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--backup-folder", default=DATABASE_BACKUP_FOLDER)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", required=True)
    args = parser.parse_args(argv)
    folder, output = Path(args.data_folder).resolve(), args.json.resolve()
    if folder == output or folder in output.parents or output.suffix != ".json":
        parser.error("Choose a JSON report outside the private data repository")
    if output.exists():
        parser.error("Refusing to overwrite an existing operation report")
    result = apply_andre_malet_correction(folder, args.backup_folder,
                                           args.expected_sha, persistence_lock)
    _write_json(output, result)
    print(result.get("error", "André Malet birth year corrected and verified."))
    print("Operation report:", output)
    if result.get("manual_reconciliation_required"):
        print("Canonical state may have changed; inspect backup and report before any retry.")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
