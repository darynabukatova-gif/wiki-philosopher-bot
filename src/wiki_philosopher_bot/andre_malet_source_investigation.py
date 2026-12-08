"""Read-only, QID-verified source comparison for the reviewed André Malet hold."""

from copy import deepcopy
from datetime import datetime, timezone
import re
from urllib.parse import quote

from wiki_philosopher_bot.config import SUMMARY_URL
from wiki_philosopher_bot.database_schema import posting_attempts
from wiki_philosopher_bot.presentation import (
    prepare_philosopher_message, summary_leading_life_year_range,
)
from wiki_philosopher_bot.utils import is_posting_candidate, is_semantically_postable_philosopher
from wiki_philosopher_bot.wikipedia_api import safe_request


QID = "Q2848226"
TITLE = "André Malet (philosopher)"
ACTION_API = "https://en.wikipedia.org/w/api.php"
REVIEWED_BNF = {"authority": "Bibliothèque nationale de France (operator-reviewed)",
                "birth": "1919-05-23", "death": "1989-10-21", "fetched_in_this_run": False}


def find_target(database):
    matches = [entry for entry in database.values() if entry.get("wikidata", {}).get("qid") == QID]
    if len(matches) != 1 or matches[0].get("title") != TITLE:
        raise ValueError("Expected exactly one canonical André Malet record with Q2848226")
    entry = matches[0]
    if not is_semantically_postable_philosopher(entry):
        raise ValueError("Target is not semantically accepted")
    wd = entry["wikidata"]
    if (wd.get("birth_year"), wd.get("death_year")) != (1920, 1989):
        raise ValueError("Canonical legacy years differ from reviewed state")
    for side, expected_year, expected_raw in (
        ("birth", 1919, "+1919-05-23T00:00:00Z"),
        ("death", 1989, "+1989-10-21T00:00:00Z"),
    ):
        evidence = wd.get(side + "_time") or {}
        if (evidence.get("status"), evidence.get("year"), evidence.get("precision"),
                evidence.get("rank"), evidence.get("raw_time")) != (
                "available", expected_year, 11, "preferred", expected_raw):
            raise ValueError("Retained {} evidence differs from reviewed state".format(side))
    return entry


def fetch_current_summary(entry, request=safe_request, now=None):
    """Use the project's safe HTTP client; verify action pageprops and REST page ID."""
    title = entry["title"]
    query = request(ACTION_API, params={"action": "query", "prop": "pageprops",
                   "titles": title, "format": "json", "formatversion": "2"})
    if not query.ok or query.response is None:
        raise ValueError("Wikipedia page identity lookup failed: {}".format(query.error_reason))
    pages = query.response.json().get("query", {}).get("pages", [])
    if len(pages) != 1:
        raise ValueError("Wikipedia identity lookup did not return one page")
    page = pages[0]
    page_id = page.get("pageid")
    if (page.get("title") != title or not isinstance(page_id, int)
            or page.get("pageprops", {}).get("wikibase_item") != QID):
        raise ValueError("Wikipedia page title/QID identity mismatch")
    url = SUMMARY_URL + quote(title.replace(" ", "_"))
    summary = request(url)
    if not summary.ok or summary.response is None:
        raise ValueError("Wikipedia summary fetch failed: {}".format(summary.error_reason))
    data = summary.response.json()
    if (data.get("title") != title or data.get("pageid") != page_id
            or not isinstance(data.get("extract"), str) or not data["extract"].strip()):
        raise ValueError("Wikipedia summary page identity/content mismatch")
    fetched_at = now or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {"title": title, "qid": QID, "pageid": page_id, "url": url,
            "summary": data["extract"], "fetched_at": fetched_at,
            "identity_verified": True}


def build_investigation(entry, current=None, fetch_error=None):
    """Pure report builder; no canonical changes or posting attempts."""
    wd = entry["wikidata"]
    stored = entry["summary"]["text"]
    hypothetical = deepcopy(entry)
    hypothetical["wikidata"]["birth_year"] = 1919
    stored_message = prepare_philosopher_message(hypothetical).message_text
    live_message = None
    live_years = None
    comparison = "fetch/identity failure"
    if current and current.get("identity_verified") and current.get("qid") == QID:
        hypothetical["summary"]["text"] = current["summary"]
        live_message = prepare_philosopher_message(hypothetical).message_text
        live_years = summary_leading_life_year_range(hypothetical)
        if current["summary"] == stored:
            comparison = "unchanged"
        elif live_years == (1920, 1989):
            comparison = "changed but still says 1920"
        elif live_years == (1919, 1989):
            comparison = "changed and now says 1919"
        elif re.search(r"(?<!\d)1920(?!\d)", current["summary"]):
            # A non-leading 1920 still needs review; the narrow lifespan parser
            # cannot establish that it is merely an unrelated historical year.
            comparison = "changed but still says 1920"
        elif live_years is None:
            comparison = "no explicit life years"
        else:
            comparison = "other explicit life years"
    source_agrees = all(
        wd[side + "_time"]["year"] == year
        for side, year in (("birth", 1919), ("death", 1989))
    )
    if not current or not current.get("identity_verified") or not source_agrees or live_years not in (None, (1919, 1989), (1920, 1989)):
        readiness = "HOLD_IDENTITY_OR_SOURCE_CONFLICT"
    elif live_years == (1920, 1989) or comparison == "changed but still says 1920":
        readiness = "READY_TO_CORRECT_BUT_SUMMARY_STALE"
    else:
        readiness = "READY_TO_REFRESH_AND_CORRECT"
    posting = {"already_posted": entry["posting"]["has_been_posted"],
               "frozen_normal_post_attempts": len(posting_attempts(entry)),
               "currently_posting_candidate": is_posting_candidate(entry)}
    if posting["already_posted"] or posting["frozen_normal_post_attempts"]:
        readiness = "HOLD_IDENTITY_OR_SOURCE_CONFLICT"
    return {
        "report_schema_version": 1, "operation": "andre_malet_source_investigation",
        "canonical_snapshot": {"title": entry["title"], "display_title": entry.get("display_title"),
            "qid": QID, "birth_year": wd["birth_year"], "death_year": wd["death_year"],
            "birth_date": wd.get("birth_date"), "death_date": wd.get("death_date"),
            "birth_time": deepcopy(wd["birth_time"]), "death_time": deepcopy(wd["death_time"]),
            "stored_summary": stored, "stored_summary_life_years": summary_leading_life_year_range(entry)},
        "current_wikipedia": current, "fetch_error": fetch_error,
        "reviewed_external_evidence": REVIEWED_BNF,
        "evidence_table": [
            {"source": "canonical legacy", "birth": 1920, "death": 1989, "precision": "integer years", "status": "stored"},
            {"source": "retained Wikidata", "birth": wd["birth_time"]["raw_time"],
             "death": wd["death_time"]["raw_time"], "precision": "day / day", "status": "preferred"},
            {"source": "current English Wikipedia", "birth": live_years[0] if live_years else None,
             "death": live_years[1] if live_years else None, "precision": "summary prose", "status": comparison},
            {"source": "BnF operator review", "birth": "1919-05-23", "death": "1989-10-21",
             "precision": "day / day", "status": "human-reviewed, not refetched"},
        ],
        "comparison": {"classification": comparison, "current_explicit_life_years": live_years,
                       "stored_equals_current": bool(current and current["summary"] == stored)},
        "hypothetical_presentation": {"heading": stored_message.splitlines()[0],
            "with_stored_summary_beginning": "\n".join(stored_message.splitlines()[:3]),
            "with_live_summary_beginning": "\n".join(live_message.splitlines()[:3]) if live_message else None},
        "posting_state": posting, "readiness": readiness,
    }
