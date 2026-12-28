"""Experimental, publication-independent memorial policy and preview helpers.

This module deliberately creates no durable memorial state and never dispatches
Telegram messages. The event key is QID-bound and date-independent so a later
correction cannot silently create a second memorial event.
"""

from datetime import date, datetime, timezone
from copy import deepcopy
from hashlib import sha256
from html import escape
import re

from wiki_philosopher_bot.config import TELEGRAM_CAPTION_MAX_LENGTH, TELEGRAM_TEXT_MAX_LENGTH
from wiki_philosopher_bot.life_date_presentation import format_life_dates_for_production
from wiki_philosopher_bot.portrait_post_preview import (
    _content_fingerprint, _fingerprint, caption_length, portrait_credit,
    verify_preview_payload,
)
from wiki_philosopher_bot.portraits import download_portrait, validate_portrait
from wiki_philosopher_bot.presentation import (
    format_external_reading_links, format_quote_attribution, normalize_quote_text,
)
from wiki_philosopher_bot.reviewed_life_dates import validate_reviews

MEMORIAL_EVENT_VERSION = "memorial-event-v1"
DEFAULT_MEMORIAL_FRESHNESS_DAYS = 30
GREGORIAN = "http://www.wikidata.org/entity/Q1985727"


def memorial_event_id(qid):
    """Return the stable QID-bound identity for one person's death event."""
    if not isinstance(qid, str) or not re.fullmatch(r"Q[1-9][0-9]*", qid):
        raise ValueError("a verified Wikidata QID is required")
    return sha256((MEMORIAL_EVENT_VERSION + "\n" + qid + "\ndeath").encode()).hexdigest()


def _exact_death_evidence(entry):
    wd = entry.get("wikidata", {}) if isinstance(entry, dict) else {}
    evidence = wd.get("death_time")
    if not isinstance(evidence, dict) or evidence.get("status") != "available":
        return None, "death evidence is missing or unavailable"
    if evidence.get("property") != "P570":
        return None, "death evidence is not Wikidata P570"
    if evidence.get("precision_kind") != "day" or evidence.get("precision") != 11:
        return None, "death evidence does not establish an exact day"
    if evidence.get("calendar_model") != GREGORIAN:
        return None, "death evidence does not use the supported Gregorian calendar"
    raw = evidence.get("raw_time")
    if not isinstance(raw, str):
        return None, "death evidence has no retained raw time"
    match = re.fullmatch(r"([+-]\d{4,})-(\d{2})-(\d{2})T00:00:00Z", raw)
    if not match or int(match.group(1)) <= 0:
        return None, "death evidence raw time is malformed or outside CE date handling"
    try:
        precise = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None, "death evidence raw time is not a valid date"
    stored = wd.get("death_date")
    if stored != precise.isoformat():
        return None, "stored death date conflicts with retained P570 evidence"
    if wd.get("death_year") not in (None, precise.year):
        return None, "stored death year conflicts with exact death evidence"
    reviews = wd.get("reviewed_life_dates")
    decision = reviews.get("death_date") if isinstance(reviews, dict) else None
    if not isinstance(decision, dict):
        return precise, "exact death date lacks a reviewed decision with source URLs"
    if decision.get("value") != precise.isoformat():
        return precise, "reviewed death date conflicts with retained P570 evidence"
    source_urls = decision.get("source_urls")
    if not isinstance(source_urls, list) or not source_urls or not all(
        isinstance(url, str) and url.startswith(("https://", "http://")) for url in source_urls
    ):
        return precise, "reviewed death date lacks source URLs"
    review_errors = validate_reviews(wd)
    if review_errors:
        return precise, "reviewed death-date metadata is invalid: " + "; ".join(review_errors)
    return precise, None


def evaluate_memorial_eligibility(
    entry, *, today=None, freshness_days=DEFAULT_MEMORIAL_FRESHNESS_DAYS,
    existing_publications=(),
):
    """Evaluate one possible public memorial event without mutating its record.

    The 30-day window is inclusive: an exact death date from today through
    today minus 30 calendar days is fresh. Dates are compared as UTC civil
    dates; no local time-of-day inference is made.
    """
    today = today or datetime.now(timezone.utc).date()
    if isinstance(today, datetime):
        today = (today if today.tzinfo else today.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).date()
    if not isinstance(today, date):
        raise ValueError("today must be a date")
    if type(freshness_days) is not int or freshness_days < 0:
        raise ValueError("freshness_days must be a non-negative integer")
    reasons = []
    title = entry.get("title") if isinstance(entry, dict) else None
    wd = entry.get("wikidata", {}) if isinstance(entry, dict) else {}
    qid = wd.get("qid") if isinstance(wd, dict) else None
    if not isinstance(entry, dict) or not isinstance(title, str) or not title:
        reasons.append("canonical philosopher record is missing")
    evaluation = entry.get("evaluation") if isinstance(entry, dict) else None
    if not isinstance(evaluation, dict) or evaluation.get("status") != "accepted":
        reasons.append("philosopher identity is not accepted")
    if not re.fullmatch(r"Q[1-9][0-9]*", str(qid or "")):
        reasons.append("verified QID is missing")
    if not isinstance(wd, dict) or wd.get("status") != "available":
        reasons.append("Wikidata identity data is unavailable")
    death_date, evidence_error = _exact_death_evidence(entry)
    if evidence_error:
        reasons.append(evidence_error)
    event_id = memorial_event_id(qid) if isinstance(qid, str) and re.fullmatch(r"Q[1-9][0-9]*", qid) else None
    if death_date is not None:
        age_days = (today - death_date).days
        if age_days < 0:
            reasons.append("death date is in the future")
        elif age_days > freshness_days:
            reasons.append("death event is stale for the {}-day memorial window".format(freshness_days))
    else:
        age_days = None
    if not isinstance(existing_publications, (list, tuple)):
        existing_publications = ()
    existing = [event for event in existing_publications if isinstance(event, dict)
                and event.get("event_id") == event_id]
    if existing:
        if any(event.get("state") == "sent" for event in existing):
            reasons.append("memorial event is already published")
        else:
            reasons.append("memorial event already has a publication record")
    elif event_id and any(isinstance(event, dict) and event.get("qid") == qid
                          for event in existing_publications):
        reasons.append("a prior QID-bound event exists; possible death-date correction requires review")
    return {
        "eligible": not reasons, "reasons": reasons, "title": title, "qid": qid,
        "event_id": event_id, "death_date": death_date.isoformat() if death_date else None,
        "age_days": age_days, "freshness_days": freshness_days,
        "evaluated_date_utc": today.isoformat(),
        "private_notification_authorizes_publication": False,
    }


def _display_death_date(value):
    parsed = date.fromisoformat(value)
    return "{} {} {}".format(parsed.day, parsed.strftime("%B"), parsed.year)


def format_memorial_text(entry, death_date, selected_quote=None):
    """Format the complete text-only memorial with shared safe renderers."""
    parsed = date.fromisoformat(death_date)
    display_title = entry.get("display_title") or entry.get("title")
    if not isinstance(display_title, str) or not display_title:
        raise ValueError("memorial requires a display title")
    life = format_life_dates_for_production(entry).get("text", "")
    heading = "<b>{}</b>".format(escape(" ".join(filter(None, (display_title, life)))))
    date_line = "Died: {}".format(_display_death_date(parsed.isoformat()))
    summary = entry.get("summary", {}).get("text") or "No summary available."
    lines = ["<b>In memoriam</b>", "", heading, date_line, "", escape(summary)]
    if isinstance(selected_quote, dict) and isinstance(selected_quote.get("text"), str) and selected_quote["text"]:
        quote = escape(normalize_quote_text(selected_quote["text"]))
        lines.extend(("", "<i>{}</i>".format(quote)))
        attribution = format_quote_attribution(selected_quote)
        if attribution:
            lines.extend(("", escape(attribution)))
    title = entry["title"]
    lines.extend(("", '<a href="https://en.wikipedia.org/wiki/{}">Wikipedia article</a>'.format(
        escape(title.replace(" ", "_"), quote=True))))
    external = format_external_reading_links(entry.get("external_links"))
    if external:
        lines.extend(("", external))
    return "\n".join(lines)


def prepare_memorial_preview(entry, eligibility, selected_quote, resolver, asset_dir, *,
                             download=download_portrait,
                             destination="memorial-channel-preview"):
    """Prepare a read-only text/photo preview; never creates durable state."""
    result = {"eligibility": deepcopy(eligibility), "mode": None,
              "message_html": None, "caption_html": None, "portrait": None,
              "attribution_html": None, "media": None, "fallback_reason": None}
    if not eligibility.get("eligible"):
        result["fallback_reason"] = "ineligible memorial event"
        return result
    message = format_memorial_text(entry, eligibility["death_date"], selected_quote)
    if len(message) > TELEGRAM_TEXT_MAX_LENGTH and selected_quote is not None:
        message = format_memorial_text(entry, eligibility["death_date"], None)
        result["quote_omitted"] = "complete memorial text exceeded Telegram's text limit"
    if len(message) > TELEGRAM_TEXT_MAX_LENGTH:
        raise ValueError("complete memorial text exceeds Telegram's limit")
    qid = eligibility["qid"]
    result.update(mode="text", message_html=message)

    def freeze_text():
        payload = {
            "version": 1, "mode": "text", "destination": destination,
            "parse_mode": "HTML", "title": entry["title"], "qid": qid,
            "quote_fingerprint": None, "message_html": message,
            "caption_html": None, "media": None,
            "attribution_html": None, "portrait": None,
        }
        payload["content_fingerprint"] = _content_fingerprint(payload)
        payload["fingerprint"] = _fingerprint(payload)
        verify_preview_payload(payload)
        result["payload"] = payload

    portrait = resolver.resolve(qid)
    result["portrait"] = deepcopy(portrait)
    if not isinstance(portrait, dict):
        result["fallback_reason"] = "invalid portrait metadata: expected an object"
        freeze_text()
        return result
    if portrait.get("status") != "available":
        result["fallback_reason"] = portrait.get("reason") or portrait.get("status")
        freeze_text()
        return result
    try:
        errors = validate_portrait(portrait, qid)
    except (AttributeError, TypeError):
        errors = ["malformed portrait fields"]
    if errors:
        result["fallback_reason"] = "invalid portrait metadata: " + "; ".join(errors)
        freeze_text()
        return result
    credit = portrait_credit(portrait["selected"])
    caption = message + "\n\n" + credit
    try:
        units = caption_length(caption)
    except ValueError as exc:
        result["fallback_reason"] = "invalid portrait caption: " + str(exc)
        freeze_text()
        return result
    result["caption_length_utf16"] = units
    if units > TELEGRAM_CAPTION_MAX_LENGTH:
        result["fallback_reason"] = "complete memorial caption exceeds Telegram's limit"
        freeze_text()
        return result
    try:
        asset = download(portrait, asset_dir)
    except Exception as exc:
        # A preview must remain safe and useful when the shared downloader
        # reports a network or validation failure.
        result["fallback_reason"] = "portrait download or validation failed: " + str(exc)
        freeze_text()
        return result
    media = {key: asset[key] for key in ("sha256", "mime", "byte_count", "width", "height")}
    from pathlib import Path
    media.update(filename=Path(asset["path"]).name, kind="portrait", position=1)
    payload = {
        "version": 1, "mode": "photo", "destination": destination,
        "parse_mode": "HTML", "title": entry["title"], "qid": qid,
        "quote_fingerprint": None, "message_html": None,
        "caption_html": caption, "media": media,
        "attribution_html": credit, "portrait": deepcopy(portrait),
    }
    payload["content_fingerprint"] = _content_fingerprint(payload)
    payload["fingerprint"] = _fingerprint(payload)
    verify_preview_payload(payload, asset_dir)
    result.update(mode="photo", message_html=None, caption_html=caption,
                  attribution_html=credit, media=media, payload=payload)
    return result
