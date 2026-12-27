"""Guarded, default-dry-run application of reviewed display metadata."""

import argparse
from pathlib import Path

from wiki_philosopher_bot.cli.check_recent_deaths import write_result_json
from wiki_philosopher_bot.reviewed_display_application import apply_reviewed_display_metadata


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", type=Path, required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--backup-folder", type=Path)
    parser.add_argument("--apply", action="store_true", help="Persist after all guards pass")
    args = parser.parse_args(argv)
    try:
        if args.apply and args.backup_folder is None:
            raise ValueError("--backup-folder is required with --apply")
        result = apply_reviewed_display_metadata(
            args.data_folder, args.expected_sha, apply=args.apply,
            backup_folder=args.backup_folder,
        )
    except (ValueError, OSError, RuntimeError) as exc:
        write_result_json({"ok": False, "error": str(exc)}, args.json)
        return 1
    write_result_json(result, args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
