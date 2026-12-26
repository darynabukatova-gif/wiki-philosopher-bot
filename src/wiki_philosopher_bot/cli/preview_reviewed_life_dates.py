"""Replay rejected claims against disposable copies; no apply mode."""

import argparse
from copy import deepcopy
from datetime import date
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock
from unittest.mock import patch

from wiki_philosopher_bot import evaluation
from wiki_philosopher_bot.cache import database_file_sha256, load_database, rewrite_database
from wiki_philosopher_bot.cli import check_recent_deaths, refresh_wikidata_dates, refresh_wikidata_life_evidence
from wiki_philosopher_bot.database_schema import serialize_database_entries
from wiki_philosopher_bot.death_reporting import build_historical_death_report
from wiki_philosopher_bot.life_date_presentation import format_life_dates_coarse_disambiguated
from wiki_philosopher_bot.life_date_review_notes import CANONICAL_PREVIEWS, REVIEWS
from wiki_philosopher_bot.reviewed_birth_year_correction import repository_snapshot
from wiki_philosopher_bot.reviewed_birth_year_proposal import REVIEWED
from wiki_philosopher_bot.reviewed_life_dates import KEY, reviewed_disagreements
from wiki_philosopher_bot.utils import is_posting_candidate
from wiki_philosopher_bot.wikipedia_api import BatchLookupResult


PRIOR = {
    "Q28033742": ("2026-12-08T23:32:13+00:00", "4f6ab67",
                  "https://www.balliol.ox.ac.uk/news/2024/november/alan-montefiore-1926-2024"),
    "Q708836": ("2026-12-08T23:32:13+00:00", "4f6ab67",
                "https://entities.oclc.org/worldcat/entity/E39PBJgmRqXBRvHXy4kxqMwgrq.html"),
    "Q2848226": ("2026-12-25T17:45:09+00:00", "cff0872",
                 "https://data.bnf.fr/fr/ark%3A/12148/cb12016089p.pdf"),
}


def _entity(wd, decisions):
    """Deliberately replay rejected values, not a live Wikimedia response."""
    claims = {}
    for side, prop in (("birth", "P569"), ("death", "P570")):
        year_field, date_field = side + "_year", side + "_date"
        year = decisions.get(year_field, {}).get("previous_value", wd.get(year_field))
        exact = decisions.get(date_field, {}).get("previous_value", wd.get(date_field))
        if year is None:
            continue
        raw = "+" + exact if exact else "{:+05d}-00-00".format(year)
        claims[prop] = [{"rank": "normal", "mainsnak": {"snaktype": "value", "datavalue": {
            "type": "time", "value": {"time": raw + "T00:00:00Z", "precision": 11 if exact else 9,
                                     "calendarmodel": "http://www.wikidata.org/entity/Q1985727"}}}}]
    return {"id": wd["qid"], "claims": claims}


def _snapshot(entry):
    return {"suffix": format_life_dates_coarse_disambiguated(entry)["text"],
            "posting_candidate": is_posting_candidate(entry)}


def _structured_refresh(db, titles, folder):
    proposals, result = refresh_wikidata_life_evidence.collect_proposals(db, titles)
    refresh_wikidata_life_evidence.apply_proposals(db, proposals)
    rewrite_database(db, "database.jsonl", folder, Lock())
    return result


def build_preview(database, digest, candidate_reviewed_at):
    rows = []
    proposals = dict(CANONICAL_PREVIEWS)
    for review in REVIEWED:
        proposals[review.qid] = {"birth_year": (review.old, review.proposed)}
    for qid, fields in proposals.items():
        matches = [e for e in database.values() if e["wikidata"].get("qid") == qid]
        if len(matches) != 1 or matches[0]["evaluation"]["status"] != "accepted":
            raise ValueError("Expected one accepted review target: " + qid)
        original = matches[0]
        candidate = deepcopy(original)
        wd = candidate["wikidata"]
        if wd.get(KEY):
            raise ValueError("Already reviewed: " + qid)
        for field, (previous, value) in fields.items():
            if wd.get(field) != (value if qid in PRIOR else previous):
                raise ValueError("Unexpected canonical value for " + qid + " " + field)
            if qid in PRIOR:
                stamp, commit, url = PRIOR[qid]
                review = next(r for r in REVIEWED if r.qid == qid)
                urls = [url]
                reason = "Phase 10A.3 operator review ({}): {}. Applied in private commit {}.".format(
                    review.authority, review.statement, commit)
            else:
                stamp = candidate_reviewed_at
                reason = "Phase 10A.7 preview only: " + REVIEWS[qid][1]
                urls = [source[1] for source in REVIEWS[qid][2]]
            wd[field] = value
            wd.setdefault(KEY, {})[field] = {
                "previous_value": previous, "value": value, "reason": reason, "source_urls": urls,
                "reviewed_at": stamp, "observed_evidence": deepcopy(wd.get(field.split("_")[0] + "_time")),
            }
        title = candidate["title"]
        replay = _entity(wd, wd[KEY])
        seen = {"before": _snapshot(original), "proposed": _snapshot(candidate)}
        with TemporaryDirectory(prefix="life-date-preview-") as folder:
            path = Path(folder) / "database.jsonl"
            for name, module, runner in (
                ("legacy_refresh", refresh_wikidata_dates, refresh_wikidata_dates.run_apply),
                ("exact_date_refresh", refresh_wikidata_dates,
                 lambda db, titles, folder: refresh_wikidata_dates.run_exact_date_enrichment(
                     db, titles, folder, apply=True)),
                ("recent_death_monitor", check_recent_deaths, check_recent_deaths.run_apply),
                ("structured_evidence_refresh", refresh_wikidata_life_evidence, _structured_refresh),
            ):
                path.write_bytes(serialize_database_entries([candidate]))
                disposable = load_database(path.name, folder)
                with patch.object(module, "get_wikidata_entities_batch",
                                  return_value=BatchLookupResult({qid: replay}, None)):
                    result = runner(disposable, [title], folder)
                reread = load_database(path.name, folder)[title]
                assert result["operational_failures"] == 0, result
                assert reread["wikidata"][KEY] == wd[KEY]
                assert all(reread["wikidata"][field] == decision["value"]
                           for field, decision in wd[KEY].items())
                assert reread["posting"] == original["posting"]
                assert reread.get("recent_death_notifications") == original.get("recent_death_notifications")
                seen[name] = {
                    **_snapshot(reread), "disagreements": reviewed_disagreements(reread["wikidata"])}
            # A reconstruction is only needed on a cache miss. Force one in
            # the fixture and supply the same rejected source claim.
            rebuild = deepcopy(candidate)
            rebuild["wikidata"]["status"] = "unknown"
            path.write_bytes(serialize_database_entries([rebuild]))
            disposable = load_database(path.name, folder)
            evaluation.prepare_entity_cached(title, disposable, {title: qid}, {qid: replay},
                                             {"prepared_entities": 0}, Lock(), Lock(), folder)
            reread = load_database(path.name, folder)[title]
            assert reread["wikidata"][KEY] == wd[KEY]
            assert all(reread["wikidata"][field] == decision["value"]
                       for field, decision in wd[KEY].items())
            assert reread["posting"] == original["posting"]
            seen["evaluation_reconstruction"] = {
                **_snapshot(reread), "disagreements": reviewed_disagreements(reread["wikidata"])}
        if qid == "Q365733":
            stale = deepcopy(candidate)
            stale["summary"].update(source="Wikipedia", text="Adolphe Franck (1809 – 11 March 1893) was a philosopher.")
            seen["future_stale_summary_blocked"] = not is_posting_candidate(stale)
            assert seen["future_stale_summary_blocked"]
        if qid == "Q2372894":
            def counts(records, snapshot_digest):
                result = build_historical_death_report(
                    records, date(1706, 1, 1), date(1715, 12, 31), database_sha256=snapshot_digest
                )["interval_results"]
                return {"exact_deaths": result["exact_deaths"],
                        "year_only_potential_matches": result["year_only_potential_matches"],
                        "target_exact_deaths": sum(row["title"] == title for row in result["rows"])}
            hypothetical = {**database, title: candidate}
            proposed_sha = sha256(serialize_database_entries(list(hypothetical.values()))).hexdigest()
            seen["historical_death_counts"] = {"before": counts(database, digest),
                                               "proposed": counts(hypothetical, proposed_sha)}
            assert seen["historical_death_counts"]["before"]["target_exact_deaths"] == 1
            assert seen["historical_death_counts"]["proposed"]["target_exact_deaths"] == 0
        rows.append({"title": title, "qid": qid, "already_applied": qid in PRIOR,
                     "proposed_metadata": wd[KEY], "verification": seen})
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", type=Path, required=True)
    parser.add_argument("--json", type=Path, required=True)
    parser.add_argument("--reviewed-at", required=True, help="preview timestamp (ISO 8601 with timezone)")
    args = parser.parse_args(argv)
    folder, output = args.data_folder.resolve(), args.json.resolve()
    if folder == output or folder in output.parents or output.suffix != ".json":
        parser.error("Choose JSON output outside the authoritative checkout")
    state = repository_snapshot(folder)
    if Path(state["root"]).resolve() != folder:
        parser.error("Choose the private Git repository root")
    def authoritative_bytes():
        return subprocess.check_output(
            ["git", "-C", str(folder), "show", "origin/main:database.jsonl"], timeout=30)
    local_before = database_file_sha256("database.jsonl", str(folder))
    blob = authoritative_bytes()
    before = sha256(blob).hexdigest()
    with TemporaryDirectory(prefix="authoritative-life-date-snapshot-") as disposable:
        (Path(disposable) / "database.jsonl").write_bytes(blob)
        data = load_database("database.jsonl", disposable)
        rows = build_preview(data, before, args.reviewed_at)
    after = sha256(authoritative_bytes()).hexdigest()
    local_after = database_file_sha256("database.jsonl", str(folder))
    if before != after or local_before != local_after or state != repository_snapshot(folder):
        raise RuntimeError("Authoritative checkout changed while previewing")
    check_recent_deaths.write_result_json({
        "operation": "preview_reviewed_life_dates", "read_only": True, "repository": state,
        "source_replay": "Synthetic rejected claims, not live upstream observations.",
        "observed_evidence_basis": "Retained evidence in the audited canonical snapshot; "
                                   "Phase 10A.8b must verify the review provenance before writing metadata.",
        "audited_ref": "origin/main", "sha256_before": before, "sha256_after": after,
        "working_copy_sha256_before": local_before, "working_copy_sha256_after": local_after,
        "records": rows}, output)
    print("Verified {} read-only protection previews. Report: {}".format(len(rows), output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
