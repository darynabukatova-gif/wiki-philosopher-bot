"""One reviewed Plantinga application, using the canonical database safeguards."""
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import argparse
import json

from . import cache
from .memorial_preview import GREGORIAN, evaluate_memorial_eligibility
from .presentation import prepare_philosopher_message
from .reviewed_life_dates import KEY
from .wikipedia_api import wikidata_time_claim_evidence

QID = "Q355201"
TITLE = "Alvin Plantinga"
DEATH = "2026-12-22"
APPROVED_EVIDENCE_SHA256 = "50b4209ca813667a14270526edfdd67ed8d576c14074dac05dff6d301aab6e3a"
OLD_BIOGRAPHY = ("alvin carl plantinga is an american analytic philosopher and theologian "
                 "who works primarily in the fields of philosophy of religion, epistemology, and logic.")
BIOGRAPHY = ("Alvin Plantinga was an American philosopher and theologian whose work focused on "
             "philosophy of religion, epistemology, and logic. He taught at Calvin College "
             "and the University of Notre Dame.")
SOURCES = (
    "https://www.apaonline.org/news/741300/In-Memoriam-Alvin-Plantinga.htm",
    "https://societyofchristianphilosophers.com/content.aspx?club_id=560358&item_id=143869&page_id=5",
    "https://ndworks.nd.edu/news/alvin-plantinga-professor-emeritus-of-philosophy/",
)


def verify_observation(observation, *, now):
    """Check all current claims, including lower ranked competing statements."""
    try:
        retrieved = datetime.fromisoformat(observation["retrieved_at"])
        reviewed = datetime.fromisoformat(observation["reviewed_at"])
        if not retrieved <= reviewed <= now:
            raise ValueError("unexpected review timeline")
        entity = observation["entity"]
        if (entity["id"], entity["title"], entity["label"]) != (QID, TITLE, TITLE):
            raise ValueError("Wikidata identity mismatch")
        claims = entity["claims"]["P570"]
        if not isinstance(claims, list) or not claims:
            raise ValueError("missing P570 claims")
        candidates = []
        for claim in claims:
            if claim["rank"] == "deprecated":
                continue
            snak = claim["mainsnak"]
            value = snak["datavalue"]["value"]
            if (claim["rank"] not in ("normal", "preferred")
                    or not claim["id"].startswith(QID + "$")
                    or snak["property"] != "P570" or snak["snaktype"] != "value"
                    or snak["datatype"] != "time" or snak["datavalue"]["type"] != "time"
                    or value["precision"] != 11 or value["calendarmodel"] != GREGORIAN
                    or value["time"] != "+" + DEATH + "T00:00:00Z"
                    or any(type(value[f]) is not int or value[f] != 0
                           for f in ("before", "after", "timezone")) or claim.get("qualifiers")):
                raise ValueError("conflicting or non-exact P570 evidence")
            candidates.append(claim)
        if not candidates:
            raise ValueError("no current P570 statement")
        statement = min(candidates, key=lambda c: (c["rank"] != "preferred", c["id"]))
        return wikidata_time_claim_evidence("P570", statement), statement
    except (KeyError, AttributeError, TypeError):
        raise ValueError("malformed reviewed Wikidata observation") from None


def build_proposal(database, observation, *, expected_qid, now):
    if expected_qid != QID:
        raise ValueError("expected QID differs from this approved application")
    evidence, statement = verify_observation(observation, now=now)
    matches = [e for e in database.values() if e["wikidata"].get("qid") == expected_qid]
    if len(matches) != 1 or matches[0]["title"] != TITLE:
        raise ValueError("expected unique canonical Plantinga identity")
    old = matches[0]
    wd = old["wikidata"]
    if (old["evaluation"]["status"] != "accepted" or wd["status"] != "available"
            or (wd.get("birth_year"), wd.get("birth_date"), wd.get("death_year"), wd.get("death_date"))
            != (1932, "1932-11-15", 2026, DEATH)):
        raise ValueError("unexpected canonical identity, acceptance, or life dates")
    stamp = observation["reviewed_at"]
    decision = dict(value=DEATH, previous_value=DEATH,
                    reason="Exact death day verified against three institutional memorials and Wikidata.",
                    source_urls=list(SOURCES), reviewed_at=stamp, observed_evidence=evidence,
                    source_observation=dict(retrieved_at=observation["retrieved_at"], statement=statement))
    summary = dict(text=BIOGRAPHY, source="reviewed", fetched_at=None,
                   review=dict(qid=QID, previous_value=OLD_BIOGRAPHY,
                               reason="Approved biography with restored capitalization and historical tense.",
                               source_urls=list(SOURCES), reviewed_at=stamp))
    existing = wd.get(KEY, {}).get("death_date")
    if (existing, wd.get("death_time"), old["summary"]) == (decision, evidence, summary):
        return old, deepcopy(old)
    if (existing is not None or wd.get("death_time") is not None
            or old["summary"] != dict(text=OLD_BIOGRAPHY, source="Wikipedia", fetched_at=None)):
        raise ValueError("unexpected retained evidence, death review, or biography")
    if "death_year" in wd.get(KEY, {}) and wd[KEY]["death_year"]["value"] != 2026:
        raise ValueError("conflicting reviewed death year")
    new = deepcopy(old)
    new["summary"] = summary
    new["wikidata"]["death_time"] = evidence
    new["wikidata"].setdefault(KEY, {})["death_date"] = decision
    return old, new


def apply_reviewed_memorial(folder, expected_sha, observation, *, expected_qid,
                            apply=False, backup_folder=None, now=None):
    now = now or datetime.now(timezone.utc)
    folder = Path(folder).resolve()
    path = folder / "database.jsonl"
    if path.is_symlink():
        raise ValueError("database must be a regular file, not a symlink")
    if apply:
        if backup_folder is None:
            raise ValueError("explicit external backup folder required")
        backup_folder = Path(backup_folder).resolve()
        repo = next((p for p in (folder, *folder.parents)
                     if (p / ".git" / "HEAD").is_file() or (p / ".git").is_file()), folder)
        if backup_folder == repo or repo in backup_folder.parents:
            raise ValueError("backup folder must be outside the data checkout")
    raw = path.read_bytes()
    actual = sha256(raw).hexdigest()
    if actual != expected_sha:
        raise ValueError("database SHA-256 differs from expected snapshot")
    database = cache.load_database(path.name, str(folder))
    if path.read_bytes() != raw:
        raise ValueError("database changed during read")
    old, new = build_proposal(database, observation, expected_qid=expected_qid, now=now)
    candidate = {**database, TITLE: new}
    cache._validate_database_mapping(candidate)
    report = dict(outcome="already_applied" if old == new else "dry_run",
                  canonical_sha_before=actual, canonical_sha_after=actual, backup=None)
    def view(entry):
        return dict(summary=entry["summary"], death_time=entry["wikidata"].get("death_time"),
                    reviewed_death_date=entry["wikidata"].get(KEY, {}).get("death_date"),
                    memorial_eligibility=evaluate_memorial_eligibility(entry, today=now),
                    normal_heading=prepare_philosopher_message(entry).message_text.splitlines()[0])
    report.update(before=view(old), after=view(new))
    if apply and old != new:
        backup_folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        backup = cache.create_database_backup(str(folder), backup_folder=str(backup_folder),
                                              label="reviewed-plantinga-memorial", preserve=True)
        if not backup.created or backup.sha256 != actual or Path(backup.path).read_bytes() != raw:
            raise ValueError("external backup failed integrity verification")
        report["backup"] = backup.as_report()
        report["canonical_sha_after"] = cache._rewrite_database_unlocked(
            candidate, path.name, str(folder), expected_bytes=raw)
        if cache.load_database(path.name, str(folder)) != candidate:
            raise RuntimeError("post-write validation did not match the reviewed candidate")
        report["outcome"] = "applied"
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", type=Path, required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--expected-qid", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--backup-folder", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        raw = args.evidence.read_bytes()
        if sha256(raw).hexdigest() != APPROVED_EVIDENCE_SHA256:
            raise ValueError("evidence file differs from the verified observation")
        result = apply_reviewed_memorial(
            args.data_folder, args.expected_sha, json.loads(raw), expected_qid=args.expected_qid,
            apply=args.apply, backup_folder=args.backup_folder)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.exit(1, str(exc) + "\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
