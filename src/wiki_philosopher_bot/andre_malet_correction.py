"""One reviewed, fail-closed canonical year correction; never posts or fetches."""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import subprocess

from wiki_philosopher_bot import cache
from wiki_philosopher_bot.data_quality_reporting import build_data_quality_report
from wiki_philosopher_bot.database_schema import posting_attempts, serialize_database_entries
from wiki_philosopher_bot.life_date_presentation import format_life_dates_coarse_disambiguated
from wiki_philosopher_bot.reviewed_birth_year_correction import _counts, repository_snapshot, validate_repository
from wiki_philosopher_bot.utils import (
    has_unresolved_summary_life_date_conflict, is_posting_candidate,
    is_semantically_postable_philosopher,
)


QID = "Q2848226"
TITLE = "André Malet (philosopher)"
OLD_YEAR = 1920
NEW_YEAR = 1919


def _target(database):
    matches = [entry for entry in database.values() if entry.get("wikidata", {}).get("qid") == QID]
    if len(matches) != 1 or matches[0].get("title") != TITLE:
        raise ValueError("Expected exactly one canonical André Malet record by QID")
    return matches[0]


def _verify_preconditions(database):
    entry = _target(database)
    wd = entry["wikidata"]
    if not is_semantically_postable_philosopher(entry):
        raise ValueError("Target is not accepted")
    if wd.get("birth_year") != OLD_YEAR or wd.get("death_year") != 1989:
        raise ValueError("Target legacy years differ from reviewed state")
    for side, prop, year, raw in (
        ("birth", "P569", 1919, "+1919-05-23T00:00:00Z"),
        ("death", "P570", 1989, "+1989-10-21T00:00:00Z"),
    ):
        evidence = wd.get(side + "_time") or {}
        if (evidence.get("status"), evidence.get("property"), evidence.get("year"),
                evidence.get("precision"), evidence.get("rank"), evidence.get("raw_time"),
                evidence.get("calendar_model")) != (
                "available", prop, year, 11, "preferred", raw,
                "http://www.wikidata.org/entity/Q1985727"):
            raise ValueError("Retained {} source evidence differs from reviewed claim".format(side))
    if entry["posting"]["has_been_posted"] or posting_attempts(entry):
        raise ValueError("Target is posted or has frozen normal-post attempts")
    if not is_posting_candidate(entry):
        raise ValueError("Target is not a new normal-post candidate before correction")
    candidate = deepcopy(entry)
    candidate["wikidata"]["birth_year"] = NEW_YEAR
    if not has_unresolved_summary_life_date_conflict(candidate):
        raise ValueError("Stored summary no longer has the reviewed explicit conflict")
    if is_posting_candidate(candidate):
        raise ValueError("Summary conflict does not block new post selection")
    before_suffix = format_life_dates_coarse_disambiguated(entry)["text"]
    after_suffix = format_life_dates_coarse_disambiguated(candidate)["text"]
    if (before_suffix, after_suffix) != ("(died 1989)", "(1919–1989)"):
        raise ValueError("Presentation differs from reviewed preview")
    return entry, before_suffix, after_suffix


def verify_one_field_diff(before, after):
    expected = deepcopy(before)
    target = _target(expected)
    if target["wikidata"]["birth_year"] != OLD_YEAR:
        raise ValueError("Unexpected old value in structural verification")
    target["wikidata"]["birth_year"] = NEW_YEAR
    if after != expected:
        raise ValueError("Structural diff contains changes outside approved birth_year")
    return {"qid": QID, "title": TITLE, "field": "wikidata.birth_year",
            "before": OLD_YEAR, "after": NEW_YEAR}


def _quality(database, digest):
    report = build_data_quality_report(database, digest)
    return {
        "structured_year_disagrees_legacy_year": report["data_quality_findings"]["structured_year_disagrees_legacy_year"]["count"],
        "summary_life_date_conflict": report["data_quality_findings"]["summary_life_date_conflict"]["count"],
        "posting_readiness": report["posting_readiness"],
    }


def apply_andre_malet_correction(folder, backup_folder, expected_sha, persistence_lock,
                                 *, _expected_counts=(1916, 1343)):
    """Apply one scalar atomically after repository, source, and posting guards."""
    folder = Path(folder).resolve()
    backup_folder = Path(backup_folder).resolve()
    report = {"report_schema_version": 1, "operation": "apply_andre_malet_birth_year",
              "ok": False, "persistence_succeeded": False, "backup": None}
    with persistence_lock:
        try:
            path = folder / "database.jsonl"
            original_bytes = path.read_bytes()
            before_sha = sha256(original_bytes).hexdigest()
            report["canonical_sha_before"] = before_sha
            state = repository_snapshot(folder)
            report["repository"] = state
            validate_repository(folder, state)
            if before_sha != expected_sha:
                raise ValueError("Canonical SHA differs from reviewed snapshot")
            if folder == backup_folder or folder in backup_folder.parents:
                raise ValueError("Keep backup outside private repository")
            before = cache.load_database(path.name, str(folder))
            counts = _counts(before)
            if (counts["records"], counts["accepted"]) != _expected_counts:
                raise ValueError("Canonical population differs from reviewed counts")
            entry, before_suffix, after_suffix = _verify_preconditions(before)
            if serialize_database_entries(list(before.values())) != original_bytes:
                raise ValueError("Canonical serialization would rewrite unrelated bytes")
            candidate = deepcopy(before)
            candidate[entry["title"]]["wikidata"]["birth_year"] = NEW_YEAR
            expected_diff = verify_one_field_diff(before, candidate)
            candidate_bytes = serialize_database_entries(list(candidate.values()))
            quality_before = _quality(before, before_sha)
            report.update(record_counts_before=counts, expected_field_diff=expected_diff,
                          presentation={"before": before_suffix, "after": after_suffix},
                          quality_before=quality_before)
            if repository_snapshot(folder) != state or path.read_bytes() != original_bytes:
                raise ValueError("Repository or canonical data changed during preflight")
            backup_folder.mkdir(parents=True, exist_ok=True)
            backup = cache.create_database_backup(folder, backup_folder=str(backup_folder),
                label="phase10a6-andre-malet-birth-year", kind="manual", preserve=True)
            report["backup"] = backup.as_report()
            if not backup.created or backup.sha256 != before_sha:
                raise ValueError("Verified pre-operation backup was not created")
            if Path(backup.path).read_bytes() != original_bytes or path.read_bytes() != original_bytes:
                raise ValueError("Backup/canonical bytes changed before mutation")
            cache._rewrite_database_unlocked(candidate, path.name, str(folder))
            report["persistence_succeeded"] = True
            after = cache.load_database(path.name, str(folder))
            if path.read_bytes() != candidate_bytes or _counts(after) != counts:
                raise ValueError("Post-write canonical bytes or population differ")
            field_diff = verify_one_field_diff(before, after)
            after_target = _target(after)
            if (not has_unresolved_summary_life_date_conflict(after_target)
                    or is_posting_candidate(after_target)
                    or posting_attempts(after_target)
                    or after_target["posting"]["has_been_posted"]):
                raise ValueError("Post-write posting conflict hold failed")
            after_sha = sha256(path.read_bytes()).hexdigest()
            quality_after = _quality(after, after_sha)
            if (quality_after["structured_year_disagrees_legacy_year"]
                    != quality_before["structured_year_disagrees_legacy_year"] - 1
                    or quality_after["summary_life_date_conflict"]
                    != quality_before["summary_life_date_conflict"] + 1):
                raise ValueError("Quality finding change differs from the one-field expectation")
            report.update(ok=True, validation_status="passed", canonical_sha_after=after_sha,
                record_counts_after=_counts(after), exact_field_diff=field_diff,
                quality_after=quality_after, summary_unchanged=True,
                all_other_fields_and_records_unchanged=True,
                frozen_attempts_unchanged=True, recent_death_notifications_unchanged=True,
                no_new_posting_attempts=True, posting_candidate_after=False)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            report.update(error=str(exc), validation_status="failed")
            try:
                current_sha = cache.database_file_sha256("database.jsonl", str(folder))
            except OSError:
                current_sha = None
            report["canonical_sha_after"] = current_sha
            report["manual_reconciliation_required"] = current_sha != report.get("canonical_sha_before")
    return report
