"""Verify reviewed life dates against read-only source observations."""

import argparse
import json
from pathlib import Path

from wiki_philosopher_bot.cache import database_file_sha256, load_database
from wiki_philosopher_bot.cli.check_recent_deaths import write_result_json
from wiki_philosopher_bot.life_date_verification import build_report, collect_wikimedia, select_targets
from wiki_philosopher_bot.reviewed_birth_year_correction import repository_snapshot, validate_repository


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", required=True, type=Path,
                        help="authoritative private checkout (fetch origin before running)")
    parser.add_argument("--json", required=True, type=Path)
    parser.add_argument("--observations", type=Path,
                        help="reuse a saved Wikimedia observation snapshot without network requests")
    args = parser.parse_args(argv)
    folder, output = args.data_folder.resolve(), args.json.resolve()
    if output == folder or folder in output.parents or output.suffix != ".json":
        parser.error("Choose a JSON report path outside the private repository")
    state = repository_snapshot(folder)
    validate_repository(folder, state)
    if state["head"] != state["origin_main"]:
        parser.error("Private HEAD must equal the fetched origin/main; no synchronization is performed")
    before = database_file_sha256("database.jsonl", str(folder))
    database = load_database("database.jsonl", str(folder))
    targets = select_targets(database)
    observed = (json.loads(args.observations.read_text(encoding="utf-8"))
                if args.observations else collect_wikimedia(targets))
    if set(observed) != set(targets):
        raise ValueError("Observation snapshot must contain exactly the reviewed target QIDs")
    report = build_report(database, targets, observed)
    after = database_file_sha256("database.jsonl", str(folder))
    if before != after or state != repository_snapshot(folder):
        raise RuntimeError("Authoritative checkout changed during verification; no report written")
    report.update(repository=state, canonical_database_sha256=before,
                  canonical_database_sha256_after=after, canonical_database_unchanged=True,
                  observation_mode="replayed_snapshot" if args.observations else "live")
    write_result_json(report, output)
    for row in report["records"]:
        print("{} | {} | WD: {} | enwiki: {}".format(
            row["title"], row["decision"], row["wikidata_current"]["status"],
            row["english_wikipedia_current"]["status"]))
    print("Accepted scanned: {}; flagged: {}; displayed fallback: {}".format(
        report["dataset_audit"]["accepted_scanned"], len(report["dataset_audit"]["findings"]),
        len(report["dataset_audit"]["displayed_legacy_fallback_inventory"])))
    print("Canonical database unchanged:", before)
    print("Report:", output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
