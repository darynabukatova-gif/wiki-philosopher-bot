"""Generate a local proposal. There is intentionally no apply mode."""

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from wiki_philosopher_bot.cache import database_file_sha256, load_database
from wiki_philosopher_bot.config import DATABASE_FILE
from wiki_philosopher_bot.reviewed_birth_year_proposal import build_reviewed_proposal


def write_proposal(data_folder, output):
    folder = Path(data_folder).resolve()
    path = Path(output).resolve()
    if path.suffix != ".json" or folder in path.parents:
        raise ValueError("Choose a .json report path outside the canonical data folder")
    before = database_file_sha256(DATABASE_FILE, folder)
    report = build_reviewed_proposal(load_database(DATABASE_FILE, folder))
    after = database_file_sha256(DATABASE_FILE, folder)
    if before != after:
        raise ValueError("Canonical database changed during proposal generation")
    report.update(canonical_database_sha256=before, canonical_sha_after_dry_run=after)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as handle:
            temp = Path(handle.name)
            json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", required=True, help="authoritative folder containing database.jsonl")
    parser.add_argument("--json", type=Path, default=Path("reports/data-quality/reviewed-birth-years.json"))
    args = parser.parse_args(argv)
    try:
        report = write_proposal(args.data_folder, args.json)
    except (OSError, ValueError) as error:
        parser.exit(1, "Proposal not written: {}\n".format(error))
    for row in report["proposed_corrections"]:
        print("{}: {} -> {}  {}".format(row["title"], row["current_values"]["wikidata.birth_year"],
                                         row["proposed_values"]["wikidata.birth_year"], row["readiness"]))
    print("Read-only proposal:", args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
