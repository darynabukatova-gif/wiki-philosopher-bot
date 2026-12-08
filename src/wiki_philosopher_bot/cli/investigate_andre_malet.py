"""Read-only Phase 10A.5 Wikipedia source verification for André Malet."""

import argparse
from hashlib import sha256
from pathlib import Path

from wiki_philosopher_bot.cache import load_database
from wiki_philosopher_bot.cli.targeted_data_quality_verification import _write_json
from wiki_philosopher_bot.andre_malet_source_investigation import (
    build_investigation, fetch_current_summary, find_target,
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", required=True)
    parser.add_argument("--json", type=Path, default=Path("/tmp/phase10a5-andre-malet-source-refresh.json"))
    args = parser.parse_args(argv)
    folder = Path(args.data_folder).resolve()
    output = args.json.resolve()
    if folder == output or folder in output.parents:
        parser.error("Report must be outside the canonical data repository")
    path = folder / "database.jsonl"
    before = sha256(path.read_bytes()).hexdigest()
    entry = find_target(load_database(path.name, str(folder)))
    current, error = None, None
    try:
        current = fetch_current_summary(entry)
    except (ValueError, KeyError, TypeError) as exc:
        error = str(exc)
    report = build_investigation(entry, current, error)
    after = sha256(path.read_bytes()).hexdigest()
    if before != after:
        raise RuntimeError("Canonical database changed during read-only investigation")
    report.update(canonical_sha_before=before, canonical_sha_after=after,
                  canonical_unchanged=True)
    _write_json(output, report)
    print("Readiness:", report["readiness"])
    print("Comparison:", report["comparison"]["classification"])
    print("Report:", output)
    return 0 if current else 1


if __name__ == "__main__":
    raise SystemExit(main())
