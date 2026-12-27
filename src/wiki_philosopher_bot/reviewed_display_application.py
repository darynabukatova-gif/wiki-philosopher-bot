"""Fail-closed application of the reviewed Phase 10B display metadata.

This operation changes only display/activity metadata.  It never changes life
years, exact dates, Wikidata evidence, summaries, posting state or outboxes.
"""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from threading import Lock
from datetime import datetime, timezone

from wiki_philosopher_bot import cache
from wiki_philosopher_bot.database_schema import serialize_database_entries, validate_database_entry
from wiki_philosopher_bot.reviewed_life_dates import ACTIVITY_KEY, DISPLAY_KEY
from wiki_philosopher_bot.life_date_presentation import format_life_dates_for_production, format_reviewed_activity


PLAN = {
    "Q8008045": {
        "display": {"birth": {"action": "alternative_years", "values": [1705, 1706], "approximate": False,
                                "reason": "Oxford DNB supports 1705/6; 1765 is unsafe to display as birth.",
                                "source_urls": ["https://academic.oup.com/oxford-dictionary-of-national-biography/reference/63486/reference-article-abstract/580042595?login=false"]}},
        "expected": {"birth_year": 1765, "death_year": 1743,
                     "birth_evidence": ("+1765-01-01T00:00:00Z", 9, "normal", "http://www.wikidata.org/entity/Q1985727")},
    },
    "Q7029868": {
        "display": {"birth": {"action": "approximate_point", "value": 1400,
                                "reason": "Reviewed biographical sources support an approximate birth around 1400.",
                                "source_urls": ["https://www.otago.ac.nz/library/exhibitions/authorship/cabinet3-2.html", "https://www.catholic.com/encyclopedia/nicolas-dorbellis"]}},
        "expected": {"birth_year": 1500, "death_year": 1472,
                     "birth_evidence": ("+1500-00-00T00:00:00Z", 7, "normal", "http://www.wikidata.org/entity/Q1985786")},
    },
    "Q59180": {
        "display": {"birth": {"action": "alternative_years", "values": [-412, -403], "approximate": True,
                                "reason": "Academic references preserve competing ancient birth chronologies.",
                                "source_urls": ["https://academic.oup.com/edited-volume/61673/chapter-abstract/548773420", "https://onlinelibrary.wiley.com/doi/abs/10.1002/9781118474396.wbept0276"]}},
        "expected": {"birth_year": -412, "death_year": -323,
                     "birth_evidence": ("-0400-00-00T00:00:00Z", 9, "preferred", "http://www.wikidata.org/entity/Q1985786")},
    },
    "Q310916": {
        "display": {"birth": {"action": "alternative_years", "values": [242, 245], "approximate": True,
                                "reason": "Scholarly sources give competing circa birth estimates.",
                                "source_urls": ["https://plato.stanford.edu/entries/iamblichus/", "https://academic.oup.com/edited-volume/61673/chapter-abstract/548936220"]},
                    "death": {"action": "approximate_point", "value": 325,
                               "reason": "Scholarly sources support a circa 325 death estimate.",
                               "source_urls": ["https://plato.stanford.edu/entries/iamblichus/", "https://academic.oup.com/edited-volume/61673/chapter-abstract/548936220"]}},
        "expected": {"birth_year": 240, "death_year": 320,
                     "birth_evidence": ("+0245-00-00T00:00:00Z", 9, "preferred", "http://www.wikidata.org/entity/Q1985786"),
                     "death_evidence": ("+0325-00-00T00:00:00Z", 9, "preferred", "http://www.wikidata.org/entity/Q1985786")},
    },
    "Q5521657": {
        "display": {"birth": {"action": "suppress", "reason": "205–212 are catalogued as activity years, not a lifespan.", "source_urls": ["https://iucat.iu.edu/iub/5155911"]},
                    "death": {"action": "suppress", "reason": "205–212 are catalogued as activity years, not a lifespan.", "source_urls": ["https://iucat.iu.edu/iub/5155911"]}},
        "activity": {"action": "floruit", "reason": "Catalogued activity period, separate from lifespan.", "source_urls": ["https://iucat.iu.edu/iub/5155911"], "period": {"earliest": 205, "latest": 212}},
        "expected": {"birth_year": 205, "death_year": 212,
                     "birth_evidence": ("+0205-01-01T00:00:00Z", 9, "normal", "http://www.wikidata.org/entity/Q1985727"),
                     "death_evidence": ("+0212-01-01T00:00:00Z", 9, "normal", "http://www.wikidata.org/entity/Q1985727")},
    },
    "Q905827": {
        "display": {"birth": {"action": "suppress", "reason": "Sources describe activity around 118–110 BCE, not birth.", "source_urls": ["https://en.wikipedia.org/wiki/Diodorus_of_Tyre", "https://attalus.org/names/d/diodorus.html"]},
                    "death": {"action": "suppress", "reason": "Sources describe activity around 118–110 BCE, not death.", "source_urls": ["https://en.wikipedia.org/wiki/Diodorus_of_Tyre", "https://attalus.org/names/d/diodorus.html"]}},
        "activity": {"action": "floruit", "reason": "Reviewed activity period, separate from lifespan.", "source_urls": ["https://en.wikipedia.org/wiki/Diodorus_of_Tyre", "https://attalus.org/names/d/diodorus.html"], "period": {"earliest": -118, "latest": -110}},
        "expected": {"birth_year": -150, "death_year": -200,
                     "birth_evidence": ("-0150-00-00T00:00:00Z", 7, "normal", "http://www.wikidata.org/entity/Q1985786"),
                     "death_evidence": ("-0200-00-00T00:00:00Z", 7, "normal", "http://www.wikidata.org/entity/Q1985786")},
    },
    "Q9333": {
        "display": {"birth": {"action": "suppress", "reason": "Traditional biography is historically uncertain and not a safe lifespan.", "source_urls": ["https://plato.stanford.edu/entries/laozi/"]},
                    "death": {"action": "suppress", "reason": "Traditional biography is historically uncertain and not a safe lifespan.", "source_urls": ["https://plato.stanford.edu/entries/laozi/"]}},
        "expected": {"birth_year": -604, "death_year": -500,
                     "birth_evidence": ("-0579-00-00T00:00:00Z", 7, "preferred", "http://www.wikidata.org/entity/Q1985786"),
                     "death_evidence": ("-0500-00-00T00:00:00Z", 6, "normal", "http://www.wikidata.org/entity/Q1985786")},
    },
}


def _find(database, qid):
    matches = [entry for entry in database.values() if entry.get("wikidata", {}).get("qid") == qid]
    if len(matches) != 1 or matches[0].get("evaluation", {}).get("status") != "accepted":
        raise ValueError("Expected exactly one accepted record for " + qid)
    return matches[0]


def _metadata(plan, reviewed_at):
    display = deepcopy(plan.get("display", {}))
    for decision in display.values():
        decision.update(qid=None, reviewed_at=reviewed_at)
    activity = deepcopy(plan.get("activity"))
    if activity is not None:
        activity.update(qid=None, reviewed_at=reviewed_at)
    return display, activity


def _set_qids(display, activity, qid):
    for decision in display.values():
        decision["qid"] = qid
    if activity is not None:
        activity["qid"] = qid


def _validate_source(entry, expected):
    wd = entry["wikidata"]
    for field in ("birth_year", "death_year"):
        if field in expected and wd.get(field) != expected[field]:
            raise ValueError("{} expected {}={}".format(wd["qid"], field, expected[field]))
    for side in ("birth", "death"):
        key = side + "_evidence"
        if key not in expected:
            continue
        ev = wd.get(side + "_time")
        if not isinstance(ev, dict) or tuple(ev.get(k) for k in ("raw_time", "precision", "rank", "calendar_model")) != expected[key]:
            raise ValueError("{} retained {} evidence differs from reviewed source".format(wd["qid"], side))


def _strip_review_metadata(entry):
    result = deepcopy(entry)
    result.get("wikidata", {}).pop(DISPLAY_KEY, None)
    result.get("wikidata", {}).pop(ACTIVITY_KEY, None)
    return result


def _heading_suffix(entry):
    result = format_life_dates_for_production(entry)
    suffix = result["text"]
    activity = format_reviewed_activity(entry).get("text")
    return suffix or ("({})".format(activity) if activity else "")


def apply_reviewed_display_metadata(folder, expected_sha, *, apply=False, backup_folder=None, lock=None):
    folder = Path(folder).resolve()
    path = folder / "database.jsonl"
    with lock or Lock():
        raw = path.read_bytes()
        digest = sha256(raw).hexdigest()
        report = {"operation": "reviewed_display_metadata_application", "apply": apply,
                  "ok": False, "persistence_succeeded": False, "backup": None,
                  "canonical_sha_before": digest}
        if digest != expected_sha:
            raise ValueError("Database hash changed from expected snapshot")
        database = cache.load_database(path.name, str(folder))
        candidate = deepcopy(database)
        reviewed_at = datetime.now(timezone.utc).isoformat()
        changes = []
        for qid, plan in PLAN.items():
            entry = _find(database, qid)
            _validate_source(entry, plan["expected"])
            display, activity = _metadata(plan, reviewed_at)
            _set_qids(display, activity, qid)
            wd = candidate[qid if qid in candidate else entry["title"]]["wikidata"]
            # Database mappings are title-keyed in this project.
            wd = next(v["wikidata"] for v in candidate.values() if v.get("wikidata", {}).get("qid") == qid)
            existing_display = wd.get(DISPLAY_KEY)
            existing_activity = wd.get(ACTIVITY_KEY)
            if existing_display is not None and existing_display != display:
                # Ignore only reviewed_at when checking an already-applied decision.
                normalized = deepcopy(existing_display); proposed = deepcopy(display)
                for d in list(normalized.values()) + list(proposed.values()): d.pop("reviewed_at", None)
                if normalized != proposed: raise ValueError("Conflicting existing display metadata for " + qid)
            if existing_activity is not None:
                normalized = deepcopy(existing_activity); proposed = deepcopy(activity)
                if normalized and proposed:
                    normalized.pop("reviewed_at", None); proposed.pop("reviewed_at", None)
                if normalized != proposed: raise ValueError("Conflicting existing activity metadata for " + qid)
            wd[DISPLAY_KEY] = display
            if activity is not None: wd[ACTIVITY_KEY] = activity
            changes.append({"qid": qid, "title": entry["title"], "display_fields": sorted(display), "activity": activity is not None})
        for entry in candidate.values():
            errors = validate_database_entry(entry)
            if errors: raise ValueError("Schema validation failed for {}: {}".format(entry["title"], errors))
        report["changes"] = changes
        report["planned_metadata"] = {
            qid: {"display": deepcopy(candidate[next(k for k, v in candidate.items()
                if v.get("wikidata", {}).get("qid") == qid)]["wikidata"].get(DISPLAY_KEY)),
                  "activity": deepcopy(candidate[next(k for k, v in candidate.items()
                if v.get("wikidata", {}).get("qid") == qid)]["wikidata"].get(ACTIVITY_KEY))}
            for qid in PLAN
        }
        report["display_previews"] = []
        for qid in PLAN:
            old_entry = _find(database, qid)
            new_entry = _find(candidate, qid)
            report["display_previews"].append({
                "qid": qid, "title": old_entry["title"],
                "current_suffix": format_life_dates_for_production(old_entry)["text"],
                "proposed_suffix": format_life_dates_for_production(new_entry)["text"],
                "activity": format_reviewed_activity(new_entry)["text"],
                "current_heading": "{} {}".format(old_entry.get("display_title") or old_entry["title"], _heading_suffix(old_entry)).strip(),
                "proposed_heading": "{} {}".format(new_entry.get("display_title") or new_entry["title"], _heading_suffix(new_entry)).strip(),
            })
        report["discrepancies"] = [
            "Nicolas d'Orbellis is represented as an approximate birth decision only; the retained death display remains source-derived.",
        ]
        report["scope_exclusions"] = {
            "John Major": "1469/70 tradition remains a separate verification issue; no metadata is planned.",
            "Empedocles": "unchanged pending historical review.",
            "Python of Aenus": "existing QID-bound suppression safeguard remains unchanged; no new metadata is planned.",
        }
        report["blockers"] = [
            "This run is dry-run only; no authoritative metadata was written.",
            "Apply requires an explicit backup folder outside the database folder and the expected SHA.",
        ]
        report["changed_paths"] = [
            "wikidata.{}".format(DISPLAY_KEY)
        ] + (["wikidata.{}".format(ACTIVITY_KEY)] if any(p.get("activity") for p in changes) else [])
        report["reviewed_at"] = reviewed_at
        report["canonical_fields_unchanged"] = all(_strip_review_metadata(database[q]) == _strip_review_metadata(candidate[q]) for q in database if q in candidate)
        def metadata_matches(qid, display, activity):
            original = _find(database, qid)["wikidata"]
            existing = original.get(DISPLAY_KEY)
            if existing is None:
                return False
            left, right = deepcopy(existing), deepcopy(display)
            for value in left.values(): value.pop("reviewed_at", None)
            for value in right.values(): value.pop("reviewed_at", None)
            if left != right:
                return False
            existing_activity = original.get(ACTIVITY_KEY)
            if activity is None:
                return existing_activity is None
            if existing_activity is None:
                return False
            left, right = deepcopy(existing_activity), deepcopy(activity)
            left.pop("reviewed_at", None); right.pop("reviewed_at", None)
            return left == right
        expected_metadata = {}
        for qid, item in PLAN.items():
            display, activity = _metadata(item, reviewed_at)
            _set_qids(display, activity, qid)
            expected_metadata[qid] = (display, activity)
        report["already_applied"] = all(
            metadata_matches(qid, *expected_metadata[qid]) for qid in PLAN
        )
        if apply and not report["already_applied"]:
            if backup_folder is None: raise ValueError("Explicit backup folder required for apply")
            backup_path = Path(backup_folder).resolve()
            if backup_path == folder or folder in backup_path.parents: raise ValueError("Backup must be outside database folder")
            backup = cache.create_database_backup(str(folder), backup_folder=str(backup_path), label="reviewed-display-metadata", kind="manual", preserve=True)
            if not backup.created or backup.sha256 != digest or Path(backup.path).read_bytes() != raw: raise ValueError("Backup verification failed")
            report["backup"] = backup.as_report()
            if path.read_bytes() != raw: raise ValueError("Concurrent canonical change before write")
            cache._rewrite_database_unlocked(candidate, path.name, str(folder))
            if cache.load_database(path.name, str(folder)) != candidate: raise RuntimeError("Post-write verification failed")
            report["persistence_succeeded"] = True
            report["outcome"] = "applied"
        else:
            report["outcome"] = "already_applied" if report["already_applied"] else "dry_run"
        report["canonical_sha_after"] = sha256(path.read_bytes()).hexdigest()
        report["ok"] = True
        return report
