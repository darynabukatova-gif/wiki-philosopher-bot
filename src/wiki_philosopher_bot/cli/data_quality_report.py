"""CLI for a read-only whole-dataset quality/completeness report."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from wiki_philosopher_bot.cache import database_file_sha256, load_database
from wiki_philosopher_bot.config import CANONICAL_DATA_FOLDER, DATABASE_FILE
from wiki_philosopher_bot.data_quality_reporting import build_data_quality_report


DEFAULT_REPORT_DIRECTORY = Path("reports/data-quality")


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Create a read-only whole-dataset quality/completeness report."
    )
    parser.add_argument("--data-folder", default=CANONICAL_DATA_FOLDER)
    parser.add_argument("--json", dest="json_path", help="explicit JSON output path")
    return parser.parse_args(argv)


def _output_path(value):
    if value:
        return Path(value)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    return DEFAULT_REPORT_DIRECTORY / ("data-quality-{}.json".format(timestamp))


def _write_json(path, report):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    temporary.replace(path)


def _summary(report):
    population = report["population"]
    accepted = population["semantically_accepted"]["count"]
    all_count = population["all_canonical_records"]["count"]
    summary = report["summaries"]["accepted"]["usable"]["count"]
    qid = report["wikidata"]["qid_present"]["count"]
    findings = report["data_quality_findings"]
    print("Canonical records: {}".format(all_count))
    print("Accepted: {} ({:.1f}%)".format(accepted, population["semantically_accepted"]["percentage"]))
    print("Rejected: {} ({:.1f}%)".format(population["rejected"]["count"], population["rejected"]["percentage"]))
    print("Accepted with usable summaries: {}/{} ({:.1f}%)".format(summary, accepted, report["summaries"]["accepted"]["usable"]["percentage"]))
    print("Accepted with QIDs: {}/{} ({:.1f}%)".format(qid, accepted, report["wikidata"]["qid_present"]["percentage"]))
    print("Usable quotes: {} philosophers / {} quotes".format(report["quotes"]["philosophers_with_usable_quotes"], report["quotes"]["total_usable_quotes"]))
    print("Normal-post candidates: {}".format(report["posting_readiness"]["currently_normal_posting_candidate"]))
    print("Unresolved normal-post attempts: {}".format(len(report["outbox_health"]["unresolved"]["normal_philosopher_posts"])))
    print("Quality findings: death-before-birth={}, equal-years={}, structured-year-conflicts={}".format(
        findings["death_before_birth_year"]["count"],
        findings["equal_birth_death_year"]["count"],
        findings["structured_year_disagrees_legacy_year"]["count"],
    ))


def main(argv=None):
    args = parse_args(argv)
    before = database_file_sha256(DATABASE_FILE, args.data_folder)
    database = load_database(DATABASE_FILE, args.data_folder)
    generated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    report = build_data_quality_report(
        database,
        canonical_database_sha256=before,
        generated_at=generated_at,
    )
    after = database_file_sha256(DATABASE_FILE, args.data_folder)
    if before != after:
        raise RuntimeError("canonical database changed during read-only report generation")
    report["canonical_database_sha256_after"] = after
    report["canonical_database_unchanged"] = True
    path = _output_path(args.json_path)
    _write_json(path, report)
    _summary(report)
    print("JSON report: {}".format(path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

