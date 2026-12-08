"""Fail-closed, one-operation maintenance for the two approved Phase 10A.4 years.

The operator must fetch origin before invoking this local-only operation.
There is no merge, commit, push, source refresh, or dispatch code here.
"""

from collections import Counter
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import subprocess

from wiki_philosopher_bot import cache
from wiki_philosopher_bot.data_quality_reporting import build_data_quality_report
from wiki_philosopher_bot.data_quality_targeted_verification import build_targeted_verification
from wiki_philosopher_bot.data_quality_triage import build_exception_triage
from wiki_philosopher_bot.database_schema import (
    posting_attempts, serialize_database_entries, UNRESOLVED_POSTING_ATTEMPT_STATES,
)
from wiki_philosopher_bot.life_date_presentation import format_life_dates_coarse_disambiguated
from wiki_philosopher_bot.presentation import has_definite_summary_life_date_conflict
from wiki_philosopher_bot.reviewed_birth_year_proposal import build_reviewed_proposal
from wiki_philosopher_bot.utils import is_semantically_postable_philosopher


APPROVED = (("Q28033742", 1930, 1926), ("Q708836", 2000, 1950))
PROTECTED_QID = "Q2848226"
SUFFIXES = {
    "Q28033742": ("(died 2024)", "(1926–2024)"),
    "Q708836": ("", "(born 1950)"),
    PROTECTED_QID: ("(died 1989)", "(died 1989)"),
}


def _git(folder, *args):
    return subprocess.run(
        ["git", "-C", str(folder)] + list(args), check=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30,
    ).stdout.strip()


def repository_snapshot(folder):
    return {
        "branch": _git(folder, "branch", "--show-current"),
        "head": _git(folder, "rev-parse", "HEAD"),
        "origin_main": _git(folder, "rev-parse", "origin/main"),
        "status": _git(folder, "status", "--porcelain", "--untracked-files=normal"),
        "behind_origin_main": int(_git(folder, "rev-list", "--count", "HEAD..origin/main")),
        "root": _git(folder, "rev-parse", "--show-toplevel"),
    }


def validate_repository(folder, state):
    if Path(state["root"]).resolve() != Path(folder).resolve() or not state["branch"]:
        raise ValueError("Require the private repository root on a named branch")
    if state["behind_origin_main"]:
        raise ValueError("origin/main contains {} commits absent locally; update requires human review".format(
            state["behind_origin_main"]))
    if any(line != "?? reports/" for line in state["status"].splitlines()):
        raise ValueError("Private worktree is not clean (only untracked reports/ is allowed)")
    _git(folder, "ls-files", "--error-unmatch", "database.jsonl")


def _counts(database):
    qids = Counter(entry["wikidata"]["qid"] for entry in database.values() if entry["wikidata"]["qid"])
    if any(count != 1 for count in qids.values()):
        raise ValueError("Canonical QIDs are not unique")
    return {"records": len(database),
            "accepted": sum(is_semantically_postable_philosopher(e) for e in database.values())}


def _targets(database):
    # Caller has already checked global QID uniqueness.
    return {entry["wikidata"]["qid"]: entry for entry in database.values()
            if entry["wikidata"]["qid"] in SUFFIXES}


def _audit(database, digest):
    quality = build_data_quality_report(database, digest)
    triage = build_exception_triage(database, digest)
    return {
        "phase10a": quality, "phase10a1": triage,
        "phase10a2": build_targeted_verification(database, digest),
    }


def _audit_counts(audits):
    return {
        "quality": {key: value["count"]
                    for key, value in audits["phase10a"]["data_quality_findings"].items()},
        "severity": audits["phase10a1"]["severity_counts"],
    }


def verify_two_field_diff(before, after):
    """Prove every field, including all frozen messages and provenance, unchanged except two."""
    expected = deepcopy(before)
    targets = _targets(expected)
    diffs = []
    for qid, old, new in APPROVED:
        entry = targets[qid]
        if entry["wikidata"]["birth_year"] != old:
            raise ValueError("Unexpected before value in structural verification")
        entry["wikidata"]["birth_year"] = new
        diffs.append({"qid": qid, "title": entry["title"],
                      "field": "wikidata.birth_year", "before": old, "after": new})
    if after != expected:
        raise ValueError("Structural diff contains changes outside the two approved scalar values")
    return diffs


def apply_reviewed_birth_years(
    folder, backup_folder, expected_sha, persistence_lock, *,
    corrections=APPROVED, _expected_counts=(1916, 1343),
):
    """Return a structured result on failure too. No backup until every preflight passes."""
    folder = Path(folder).resolve()
    report = {"report_schema_version": 1, "operation": "apply_reviewed_birth_years",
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
            if tuple(corrections) != APPROVED:
                raise ValueError("Only the exact approved pair is allowed; André Malet is excluded")
            if before_sha != expected_sha:
                raise ValueError("Canonical SHA differs from the reviewed snapshot")
            if folder == Path(backup_folder).resolve() or folder in Path(backup_folder).resolve().parents:
                raise ValueError("Keep backups outside the authoritative repository")
            before = cache.load_database(path.name, str(folder))
            counts = _counts(before)
            if (counts["records"], counts["accepted"]) != _expected_counts:
                raise ValueError("Canonical population differs from expected counts")
            # Reuse 10A.3 readiness, including its QID, old-value and summary guards.
            proposal = build_reviewed_proposal(before)
            preview = {row["qid"]: row for row in proposal["proposed_corrections"]}
            targets = _targets(before)
            for qid, _, _ in APPROVED:
                entry = targets[qid]
                if preview[qid]["readiness"] != "READY_TO_APPLY":
                    raise ValueError("{} is not READY_TO_APPLY".format(qid))
                if entry["posting"]["has_been_posted"]:
                    raise ValueError("{} has already been posted".format(qid))
                if any(a["state"] in UNRESOLVED_POSTING_ATTEMPT_STATES for a in posting_attempts(entry)):
                    raise ValueError("{} has an unresolved normal-post attempt".format(qid))
            if (targets[PROTECTED_QID]["wikidata"]["birth_year"] != 1920
                    or preview[PROTECTED_QID]["readiness"] != "HOLD_SUMMARY_CONFLICT"):
                raise ValueError("Protected André Malet state differs from the reviewed hold")
            candidate = deepcopy(before)
            for qid, _, new in APPROVED:
                candidate[targets[qid]["title"]]["wikidata"]["birth_year"] = new
            differences = verify_two_field_diff(before, candidate)
            # The existing canonical serializer must preserve ALL unchanged bytes.
            if serialize_database_entries(list(before.values())) != original_bytes:
                raise ValueError("Canonical serialization would rewrite unrelated bytes")
            candidate_bytes = serialize_database_entries(list(candidate.values()))
            after_targets = _targets(candidate)
            presentation = []
            for qid, expected in SUFFIXES.items():
                actual = (format_life_dates_coarse_disambiguated(targets[qid])["text"],
                          format_life_dates_coarse_disambiguated(after_targets[qid])["text"])
                if actual != expected:
                    raise ValueError("{} presentation differs from reviewed preview".format(qid))
                presentation.append({"qid": qid, "before": actual[0], "after": actual[1]})
            audits_before = _audit(before, before_sha)
            report.update(target_corrections=differences, presentation=presentation,
                          record_counts_before=counts,
                          quality_findings_before=_audit_counts(audits_before))
            # Repeat repository/hash guards immediately before the single backup.
            if repository_snapshot(folder) != state or path.read_bytes() != original_bytes:
                raise ValueError("Repository or canonical state changed during preflight")
            Path(backup_folder).mkdir(parents=True, exist_ok=True)
            backup = cache.create_database_backup(
                folder, backup_folder=backup_folder, label="phase10a4-reviewed-birth-years",
                kind="manual", preserve=True,
            )
            report["backup"] = backup.as_report()
            if not backup.created or backup.sha256 != before_sha:
                raise ValueError("Pre-operation backup failed verification")
            if Path(backup.path).read_bytes() != original_bytes or path.read_bytes() != original_bytes:
                raise ValueError("Backup or canonical bytes changed before mutation")
            # The outer lock covers the full operation; this is the existing validated atomic writer.
            cache._rewrite_database_unlocked(candidate, path.name, str(folder))
            report["persistence_succeeded"] = True
            after = cache.load_database(path.name, str(folder))
            if path.read_bytes() != candidate_bytes or _counts(after) != counts:
                raise ValueError("Post-write bytes or population differ from candidate")
            report["exact_field_diff"] = verify_two_field_diff(before, after)
            report["record_counts_after"] = _counts(after)
            for qid, _, _ in APPROVED:
                if has_definite_summary_life_date_conflict(_targets(after)[qid]):
                    raise ValueError("Post-write summary conflict")
            after_sha = sha256(path.read_bytes()).hexdigest()
            audits_after = _audit(after, after_sha)
            report.update(
                ok=True, validation_status="passed", canonical_sha_after=after_sha,
                quality_findings_after=_audit_counts(audits_after), audits_after=audits_after,
                posting_outbox_verification={
                    "all_normal_attempts_unchanged": True, "all_recent_notifications_unchanged": True,
                    "all_frozen_messages_and_fingerprints_unchanged": True, "new_attempts": 0,
                },
                non_target_records_unchanged=True, structured_evidence_bytes_unchanged=True,
                andre_malet_unchanged=True, qid_uniqueness_valid=True,
                summary_conflicts_after={qid: False for qid, _, _ in APPROVED},
            )
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            report.update(error=str(error), validation_status="failed")
            current_sha = cache.database_file_sha256("database.jsonl", str(folder))
            report["canonical_sha_after"] = current_sha
            report["manual_reconciliation_required"] = current_sha != report.get("canonical_sha_before")
    return report
