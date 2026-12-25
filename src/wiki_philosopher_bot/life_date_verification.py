"""Read-only Phase 10A.7 source checks and correction previews."""

from copy import deepcopy
from datetime import datetime, timezone
import re
from urllib.parse import quote

from wiki_philosopher_bot.database_schema import validate_database_entry
from wiki_philosopher_bot.data_quality_targeted_verification import (
    _finding_categories, _summary_range_for_review, build_targeted_verification,
)
from wiki_philosopher_bot.life_date_presentation import format_life_dates_coarse_disambiguated
from wiki_philosopher_bot.life_date_review_notes import CANONICAL_PREVIEWS, DISPLAY_PREVIEWS, REVIEWED_ON, REVIEWS
from wiki_philosopher_bot.utils import RateLimiter, is_posting_candidate, is_semantically_postable_philosopher
from wiki_philosopher_bot.wikipedia_api import (
    get_life_date_evidence_from_wikidata, get_wikidata_entities_batch, safe_request,
    wikidata_time_claim_evidence,
)


QIDS = ("Q365733", "Q120690617", "Q579194", "Q3383867", "Q2372894",
        "Q5521657", "Q7029868", "Q8008045")
EN_API = "https://en.wikipedia.org/w/api.php"
TIMEOUT, ATTEMPTS = 10, 2


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def select_targets(database):
    targets = {}
    for entry in database.values():
        qid = entry["wikidata"].get("qid")
        if qid not in QIDS:
            continue
        if qid in targets or not is_semantically_postable_philosopher(entry):
            raise ValueError("Target must be unique and accepted: " + qid)
        targets[qid] = entry
    if set(targets) != set(QIDS):
        raise ValueError("Missing canonical targets: " + ", ".join(sorted(set(QIDS) - set(targets))))
    return {qid: targets[qid] for qid in QIDS}


def _claims(entity, prop):
    claims = entity["claims"].get(prop, [])
    if not isinstance(claims, list) or not all(isinstance(c, dict) for c in claims):
        return {"status": "malformed", "claims": []}
    return {"status": "present" if claims else "absent", "claims": [
        {**{key: claim.get(key) for key in ("id", "rank", "mainsnak", "qualifiers", "references")},
         "parsed_evidence": wikidata_time_claim_evidence(prop, claim)}
        for claim in claims
    ]}


def collect_wikimedia(targets, *, fetch_entities=None, request=None, now=utc_now, limiter=None):
    """One bounded entity batch and one bounded English introduction batch."""
    fetch_entities = fetch_entities or get_wikidata_entities_batch
    request = request or safe_request
    limiter = limiter or RateLimiter(1)
    batch = fetch_entities(list(targets), limiter=limiter, timeout=TIMEOUT, max_retries=ATTEMPTS)
    fetched = now()
    result, titles = {}, {}
    for qid, entry in targets.items():
        entity = batch.data.get(qid)
        wd = {"url": "https://www.wikidata.org/wiki/" + qid, "retrieved_at": fetched}
        wiki = {"status": "not_verified", "reason": "Wikidata identity not verified"}
        if batch.error_reason:
            wd.update(status="operational_failure", reason=batch.error_reason)
        elif isinstance(entity, dict) and "missing" in entity:
            wd.update(status="absent_entity")
        elif (not isinstance(entity, dict) or entity.get("id") != qid
                or not isinstance(entity.get("claims"), dict)):
            wd.update(status="operational_failure", reason="missing or malformed entity payload")
        else:
            wd.update(status="ok", selected=get_life_date_evidence_from_wikidata(entity),
                      claims={prop: _claims(entity, prop) for prop in ("P569", "P570", "P1317", "P2031", "P2032")})
            sitelink = (entity.get("sitelinks") or {}).get("enwiki", {}).get("title")
            # A missing sitelink is not a request failure. Still check the exact canonical
            # title and require pageprops to independently establish the subject.
            titles[qid] = sitelink or entry["title"]
            wd["enwiki_sitelink_title"] = sitelink
        result[qid] = {"wikidata": wd, "english_wikipedia": wiki}
    if not titles:
        return result
    response = request(EN_API, params={
        "action": "query", "prop": "extracts|pageprops", "exintro": 1, "explaintext": 1,
        "titles": "|".join(titles.values()), "format": "json", "formatversion": 2,
    }, limiter=limiter, timeout=TIMEOUT, max_retries=ATTEMPTS)
    fetched = now()
    pages = None
    reason = response.error_reason
    if response.ok:
        try:
            pages = response.response.json()["query"]["pages"]
            if not isinstance(pages, list) or not all(isinstance(p, dict) for p in pages):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            pages, reason = None, "malformed API response"
    for qid, title in titles.items():
        wiki = {"title": title, "retrieved_at": fetched,
                "url": "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"))}
        matches = [p for p in pages or [] if p.get("title") == title]
        if pages is None or len(matches) != 1:
            wiki.update(status="operational_failure", reason=reason or "expected title not uniquely returned")
        else:
            page = matches[0]
            actual_qid = (page.get("pageprops") or {}).get("wikibase_item")
            intro = page.get("extract")
            if page.get("missing"):
                wiki.update(status="absent_page")
            elif actual_qid != qid:
                wiki.update(status="identity_unverified", returned_qid=actual_qid)
            elif not isinstance(intro, str) or not intro.strip():
                wiki.update(status="absent_introduction", pageid=page.get("pageid"))
            else:
                wiki.update(status="ok", introduction=intro, pageid=page.get("pageid"), qid=actual_qid)
        result[qid]["english_wikipedia"] = wiki
    return result


_LANDMARK = re.compile(r"\b(?:floruit|fl\.|flourished|(?:was\s+)?active)\s+(?:(?:during|from|in)\s+)?(?:c\.\s*)?(\d{2,4})\s*[-–—]\s*(\d{2,4})(?!\d)", re.I)
_YEAR = re.compile(r"(?<!\d)\d{2,4}(?!\d)")


def _explicit_summary_years(entry):
    """Audit-only leading date syntax; no inference from arbitrary prose."""
    simple = _summary_range_for_review(entry)
    if simple:
        start, sep, short = simple["start"].partition("/")
        if sep:
            end = int(start[:-len(short)] + short)
            if end < int(start):
                end += 10 ** len(short)
            births = {int(start), end}
        else:
            births = {int(start)}
        return births, {simple["end"]}
    raw = entry["summary"].get("text") or ""
    for label in (entry.get("display_title"), entry["title"]):
        if not label:
            continue
        lead = re.match(re.escape(label) + r"\s*\(([^()]*)\)", raw)
        if not lead:
            continue
        value = lead[1]
        # Unambiguous CE years only. Ignore BCE, aliases, and activity prose.
        if re.search(r"\b(?:BCE?|floruit|fl\.|active|flourished)\b", value, re.I):
            continue
        one = re.fullmatch(r"(born|died)\s+(?:c\.\s*)?([1-9]\d{2,3})", value, re.I)
        if one:
            return ({int(one[2])}, set()) if one[1].lower() == "born" else (set(), {int(one[2])})
        sides = re.fullmatch(
            r"(?:c\.\s*)?(?:(?:\d{1,2}\s+[A-Za-z]+)\s+)?([1-9]\d{2,3})\s*[-–—]\s*"
            r"(?:c\.\s*)?(?:(?:\d{1,2}\s+[A-Za-z]+)\s+)?([1-9]\d{2,3})",
            value, re.I,
        )
        if sides:
            return {int(sides[1])}, {int(sides[2])}
    return set(), set()


def _summary_references(entry):
    text = entry["summary"].get("text") or ""
    birth, death = _explicit_summary_years(entry)
    return {"leading_birth_years": sorted(birth), "leading_death_years": sorted(death),
            "numeric_tokens_for_review": _YEAR.findall(text),
            "explicit_activity_periods": [m.group() for m in _LANDMARK.finditer(text)]}


def _display_summary_conflicts(entry, display):
    differences = []
    for side, years in zip(("birth", "death"), _explicit_summary_years(entry)):
        state = display[side]
        if not years or not state["displayable"]:
            continue
        if state["source"] == "structured_range_candidate":
            matches = any(state["bounded_start"] <= year <= state["bounded_end"] for year in years)
        else:
            matches = state["selected_year"] in years
        if not matches:
            differences.append({"side": side, "summary_years": sorted(years),
                                "displayed": state["formatted_year"]})
    return differences


def scan_dataset(database):
    """Enumerate conservative audit flags, not new posting restrictions."""
    accepted = sorted((e for e in database.values() if is_semantically_postable_philosopher(e)),
                      key=lambda entry: entry["title"])
    findings, fallback_usage = [], []
    for entry in accepted:
        wd = entry["wikidata"]
        display = format_life_dates_coarse_disambiguated(entry)
        b, d = (display[side] for side in ("birth", "death"))
        raw_pair = (wd.get("birth_year"), wd.get("death_year"))
        points = all(s["displayable"] and s["source"] != "structured_range_candidate"
                     and type(s["selected_year"]) is int for s in (b, d))
        flags = []
        if points:
            start, end = b["selected_year"], d["selected_year"]
            duration = end - start - (start < 0 < end)
            if 0 <= duration <= 10:
                flags.append("displayed_point_lifespan_at_most_10_years")
        if all(type(y) is int for y in raw_pair) and raw_pair[0] > raw_pair[1]:
            if b["displayable"] != d["displayable"]:
                flags.append("reversed_canonical_chronology_one_sided_display")
        if any(tuple(map(int, match.groups())) == raw_pair
               for match in _LANDMARK.finditer(entry["summary"].get("text") or "")):
            flags.append("summary_activity_range_matches_canonical_lifespan")
        if wd.get("qid") == "Q5521657" and raw_pair == (205, 212):
            flags.append("independent_catalogue_activity_range_matches_canonical_lifespan")
        contradictions = _display_summary_conflicts(entry, display)
        if contradictions:
            flags.append("display_summary_contradiction")
        fallback_sides = [side for side in ("birth", "death")
                          if display[side]["displayable"] and display[side]["source"] == "legacy_fallback"]
        row = {"title": entry["title"], "qid": wd.get("qid"), "suffix": display["text"],
               "canonical_years": list(raw_pair), "posting_candidate": is_posting_candidate(entry),
               "source_by_side": {side: display[side]["source"] for side in ("birth", "death")}}
        if fallback_sides:
            historical_uncertainty = bool(
                re.search(r"\blittle is (?:definitively )?known\b",
                          entry["summary"].get("text") or "", re.I)
                and any(0 < display[side]["selected_year"] < 1000 for side in fallback_sides)
            )
            fallback_usage.append({**row, "sides": fallback_sides, "summary_conflicts": contradictions,
                                   "historical_uncertainty_in_local_summary": historical_uncertainty})
            if flags or historical_uncertainty:
                flags.append("displayed_legacy_fallback_requires_review")
        if flags:
            findings.append({**row, "flags": flags, "summary_conflicts": contradictions})
    return {"accepted_scanned": len(accepted), "findings": findings,
            "displayed_legacy_fallback_inventory": fallback_usage,
            "limitations": "Short spans use 0–10 years between displayed point years (no year zero). "
            "Activity matching uses explicit local ranges plus the verified Gao You lead. "
            "Only explicit leading date forms are checked for summary/display contradictions. "
            "Ancient fallback years paired with explicit uncertainty prose are review leads only. "
            "Fallback inventory is not a finding of error; no rule or record was changed."}


def _snapshot(entry):
    display = format_life_dates_coarse_disambiguated(entry)
    return {"production_suffix": display["text"], "posting_candidate": is_posting_candidate(entry),
            "quality_findings": _finding_categories(entry),
            "display_summary_conflicts": _display_summary_conflicts(entry, display)}


def preview_change(entry, *, values=None, suppress_sides=(), live_selected=None):
    """Use the production formatter on a private copy; never edit evidence."""
    if values and suppress_sides:
        raise ValueError("Canonical and display-only previews must be separate")
    candidate = deepcopy(entry)
    wd = candidate["wikidata"]
    fields = []
    if values:
        for field, (expected, proposed) in values.items():
            if field not in {"birth_year", "death_year", "birth_date", "death_date"}:
                raise ValueError("Not a canonical year/date field: " + field)
            if wd.get(field) != expected:
                raise ValueError("Reviewed old value changed: " + field)
            fields.append({"path": "wikidata." + field, "before": expected, "proposed": proposed})
            wd[field] = proposed
        errors = validate_database_entry(candidate)
        if errors:
            raise ValueError("Invalid hypothetical record: " + "; ".join(errors))
        after = _snapshot(candidate)
    else:
        masked = deepcopy(candidate)
        for side in suppress_sides:
            if side not in ("birth", "death"):
                raise ValueError("Unknown display side: " + side)
            fields.append({"path": "presentation." + side + ".suppressed", "before": False, "proposed": True})
            for suffix in ("_year", "_time"):
                masked["wikidata"][side + suffix] = None
        after = _snapshot(candidate)
        after["production_suffix"] = format_life_dates_coarse_disambiguated(masked)["text"]
        after["display_summary_conflicts"] = _display_summary_conflicts(
            candidate, format_life_dates_coarse_disambiguated(masked))
    risks = []
    for field in fields:
        key = field["path"].split(".")[-1]
        if live_selected is not None and key in ("birth_year", "death_year", "death_date"):
            if live_selected.get(key) != field["proposed"]:
                risks.append(field["path"])
    return {"kind": "canonical_year_date_correction" if values else "display_only_suppression",
            "fields": fields, "before": _snapshot(entry), "after": after,
            "structured_evidence_replacements": [],
            "value_refresh_risk": {
                "status": ("unverified" if live_selected is None and values else
                           "could_reintroduce" if risks else
                           "no_conflicting_current_selection" if values else "not_applicable"),
                "fields": risks,
                "selected_exact_days_not_proposed": {
                    side: live_selected[side + "_date"] for side in ("birth", "death")
                    if live_selected and live_selected.get(side + "_date")
                    and not wd.get(side + "_date")
                },
                "notes": "Legacy date refresh can rewrite year fields and refill an empty death_date; "
                "exact-only enrichment holds conflicts, and missing-structured-evidence backfill "
                "does not replace available retained claims. A display-only policy is independent of these writes.",
            }}


def build_report(database, targets, observed):
    titles = [(e["title"], e["title"]) for e in targets.values()]
    dossiers = build_targeted_verification(database, targets=titles)["dossiers"]
    rows = []
    for (qid, entry), dossier in zip(targets.items(), dossiers):
        decision, analysis, sources = REVIEWS[qid]
        sources = [{"publisher": name, "url": url, "finding": finding}
                   for name, url, finding in sources]
        source = observed[qid]
        wd = source["wikidata"]
        live = wd.get("selected")
        ed = entry["wikidata"]
        # Evidence can change on either side. Keep the reviewed preview visible
        # but fail closed on its readiness if the review's source basis changed.
        changed = live is None or any(
            live.get(side + "_time") != ed.get(side + "_time") for side in ("birth", "death"))
        if decision == "READY_FOR_REVIEWED_CORRECTION" and (
            changed or source["english_wikipedia"]["status"] != "ok"
        ):
            decision = "HOLD_INSUFFICIENT_EVIDENCE"
            analysis += " Current source basis differs or failed verification; re-review before correction."
        proposal = None
        if qid in CANONICAL_PREVIEWS or qid in DISPLAY_PREVIEWS:
            try:
                proposal = preview_change(entry, values=CANONICAL_PREVIEWS.get(qid),
                                          suppress_sides=DISPLAY_PREVIEWS.get(qid, ()),
                                          live_selected=live)
                proposal.update(source_urls=[item["url"] for item in sources],
                                confidence="high for the proposed scope, not an exact-date endorsement",
                                unresolved_questions=analysis)
            except ValueError as exc:
                decision = "HOLD_INSUFFICIENT_EVIDENCE"
                analysis += " " + str(exc)
        secondary = {
            "Q365733": ["PRESENTATION_SAFETY_REQUIRED"],
            "Q2372894": ["POSSIBLE_IDENTITY_MISMATCH"],
            "Q5521657": ["PRESENTATION_SAFETY_REQUIRED"],
            "Q8008045": ["HISTORICAL_UNCERTAINTY"],
        }
        dossier["summary"]["canonical_text"] = entry["summary"].get("text")
        dossier["summary"]["source"] = entry["summary"].get("source")
        dossier["summary"]["fetched_at"] = entry["summary"].get("fetched_at")
        dossier["summary"]["explicit_date_references"] = _summary_references(entry)
        dossier["posting_state"]["posted_at"] = entry["posting"].get("posted_at")
        dossier["retained_structured_evidence"] = {
            field: ed.get(field) for field in ("birth_time", "death_time")}
        wiki = source["english_wikipedia"]
        if wiki["status"] == "ok":
            intro_entry = {**entry, "summary": {"text": wiki["introduction"]}}
            wiki = {**wiki, "explicit_date_references": _summary_references(intro_entry)}
        rows.append({**dossier, "decision": decision,
                     "secondary_findings": secondary.get(qid, []),
                     "analysis": analysis, "independent_sources": sources, "wikidata_current": wd,
                     "english_wikipedia_current": wiki, "preview": proposal,
                     "structured_evidence_disposition": "Retain verbatim; no replacement proposed."})
    return {"report_schema_version": 1, "operation": "life_date_verification",
            "read_only": True, "independent_sources_reviewed_on": REVIEWED_ON,
            "records": rows, "dataset_audit": scan_dataset(database)}
