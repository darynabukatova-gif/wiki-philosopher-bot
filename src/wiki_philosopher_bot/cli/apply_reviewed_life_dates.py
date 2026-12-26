"""Fixed-scope, default-dry-run reviewed corrections. No network or dispatch."""

import argparse
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock

from wiki_philosopher_bot import cache
from wiki_philosopher_bot.cli.check_recent_deaths import write_result_json
from wiki_philosopher_bot.cli.preview_reviewed_life_dates import PRIOR
from wiki_philosopher_bot.database_schema import serialize_database_entries, validate_database_entry
from wiki_philosopher_bot.life_date_review_notes import CANONICAL_PREVIEWS, REVIEWS
from wiki_philosopher_bot.reviewed_birth_year_proposal import REVIEWED
from wiki_philosopher_bot.reviewed_life_dates import KEY


SCOPE = dict(CANONICAL_PREVIEWS)
for review in REVIEWED:
    SCOPE[review.qid] = {"birth_year": (review.proposed, review.proposed)}

EXPECTED = {
    "Q365733": ("+1810-12-01T00:00:00Z", 11, "preferred"),
    "Q120690617": ("+1979-04-08T00:00:00Z", 11, "preferred"),
    "Q28033742": ("+1926-12-29T00:00:00Z", 11, "normal"),
    "Q2848226": ("+1919-05-23T00:00:00Z", 11, "preferred"),
    "Q708836": ("+1950-00-00T00:00:00Z", 9, "normal"),
    "Q2372894": ("+1715-06-09T00:00:00Z", 11, "normal"),
}


def plan(database, verified_at):
    candidate = deepcopy(database)
    diffs = []
    for qid, fields in SCOPE.items():
        matches = [e for e in candidate.values() if e["wikidata"].get("qid") == qid]
        if len(matches) != 1 or matches[0]["evaluation"]["status"] != "accepted":
            raise ValueError("Expected unique accepted QID: " + qid)
        entry = matches[0]
        wd = entry["wikidata"]
        for field, (before, after) in fields.items():
            evidence = wd.get(field.split("_")[0] + "_time")
            if not isinstance(evidence, dict) or evidence.get("status") != "available":
                raise ValueError("Missing retained source evidence: " + qid)
            if ((evidence.get("raw_time"), evidence.get("precision"), evidence.get("rank")) != EXPECTED[qid]
                    or evidence.get("calendar_model") != "http://www.wikidata.org/entity/Q1985727"
                    or evidence.get("qualifiers") or evidence.get("qualifier_entity_ids")):
                raise ValueError("Changed source evidence: " + qid)
            expected_source = before if qid == "Q2372894" else after
            if evidence.get("year") != (1715 if qid == "Q2372894" else expected_source):
                raise ValueError("Stale source evidence: " + qid)
            existing = wd.get(KEY, {}).get(field)
            if existing is not None:
                if (existing["value"] != after or wd.get(field) != after
                        or existing.get("observed_evidence") != evidence
                        or not existing.get("verification")):
                    raise ValueError("Conflicting metadata: " + qid)
                continue
            if wd.get(KEY):
                raise ValueError("Partial metadata requires manual review: " + qid)
            if wd.get(field) != before:
                raise ValueError("Stale value: " + qid + " " + field)
        original_wd = deepcopy(wd)
        # All existing metadata must be complete and valid, never overwritten.
        if KEY in wd:
            if set(wd[KEY]) != set(fields) or validate_database_entry(entry):
                raise ValueError("Conflicting or incomplete metadata: " + qid)
            continue
        for field, (before, after) in fields.items():
            if qid in PRIOR:
                review = next(r for r in REVIEWED if r.qid == qid)
                previous = review.old
                reason = "Operator-reviewed correction already applied; original review timestamp and evidence snapshot unknown."
                urls = [PRIOR[qid][2]]
            else:
                previous = before
                reason = REVIEWS[qid][1]
                urls = [row[1] for row in REVIEWS[qid][2]]
            wd[field] = after
            wd.setdefault(KEY, {})[field] = {
                "value": after, "previous_value": previous, "reason": reason,
                "source_urls": urls, "reviewed_at": None,
                "observed_evidence": deepcopy(original_wd.get(field.split("_")[0] + "_time")),
                "verification": {"basis": "current_canonical_snapshot",
                                 "verified_at": verified_at, "original_evidence": None},
            }
            if before != after:
                diffs.append({"qid": qid, "field": "wikidata." + field, "before": before, "after": after})
            diffs.append({"qid": qid, "field": "wikidata." + KEY + "." + field,
                          "before": None, "after": wd[KEY][field]})
        errors = validate_database_entry(entry)
        if errors:
            raise ValueError(str(errors))
    return candidate, diffs


def run(folder, expected_sha, *, apply=False, backup_folder=None, lock=None):
    folder = Path(folder)
    path = folder / "database.jsonl"
    with lock or Lock():
        raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        if digest != expected_sha:
            raise ValueError("Database hash changed")
        database = cache.load_database(path.name, str(folder))
        candidate, diffs = plan(database, datetime.now(timezone.utc).isoformat())
        report = {"operation": "reviewed_life_date_application", "apply": apply,
                  "sha_before": digest, "changes": diffs, "backup": None,
                  "outcome": "already_applied" if not diffs else "dry_run"}
        if apply and diffs:
            if backup_folder is None:
                raise ValueError("Explicit backup folder required")
            if Path(backup_folder).resolve() == folder.resolve() or folder.resolve() in Path(backup_folder).resolve().parents:
                raise ValueError("Backup must be outside database folder")
            if path.read_bytes() != raw:
                raise ValueError("Concurrent change before backup")
            backup = cache.create_database_backup(str(folder), backup_folder=str(backup_folder),
                                                  label="reviewed-life-dates", kind="manual", preserve=True)
            if not backup.created or backup.sha256 != digest or Path(backup.path).read_bytes() != raw:
                raise ValueError("Backup failed verification")
            report["backup"] = backup.as_report()
            if path.read_bytes() != raw:
                raise ValueError("Concurrent change before write")
            cache._rewrite_database_unlocked(candidate, path.name, str(folder))
            reread = cache.load_database(path.name, str(folder))
            if reread != candidate:
                raise RuntimeError("Post-write verification failed; inspect backup, do not retry")
            report["outcome"] = "applied"
        report["sha_after"] = sha256(path.read_bytes()).hexdigest()
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", type=Path, required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--backup-folder", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    if args.data_folder.resolve() in args.json.resolve().parents:
        parser.error("Report must be outside database folder")
    try:
        report = run(args.data_folder, args.expected_sha, apply=args.apply, backup_folder=args.backup_folder)
    except (ValueError, OSError, RuntimeError) as exc:
        write_result_json({"ok": False, "error": str(exc)}, args.json)
        return 1
    write_result_json({"ok": True, **report}, args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
