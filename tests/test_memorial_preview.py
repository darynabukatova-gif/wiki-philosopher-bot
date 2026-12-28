from copy import deepcopy
from datetime import date
import hashlib

import pytest
from PIL import Image

from wiki_philosopher_bot.memorial_preview import (
    evaluate_memorial_eligibility, format_memorial_text, memorial_event_id,
    prepare_memorial_preview,
)


def record(death="2026-12-10"):
    year, month, day = death.split("-")
    entry = {
        "title": "Ada Example",
        "display_title": "Ada <Example>",
        "evaluation": {"status": "accepted"},
        "summary": {"text": "A hypothetical philosopher & writer."},
        "external_links": {"wikiquote": "https://en.wikiquote.org/wiki/Ada_Example"},
        "quotes": {"items": []},
        "wikidata": {
            "qid": "Q12345", "status": "available", "birth_year": 1900,
            "death_year": int(year), "death_date": death,
            "death_time": {"status": "available", "property": "P570",
                           "precision": 11, "precision_kind": "day",
                           "raw_time": "+{}-{}-{}T00:00:00Z".format(year, month, day),
                           "calendar_model": "http://www.wikidata.org/entity/Q1985727"},
            "reviewed_life_dates": {"death_date": {
                "value": death, "previous_value": None,
                "reason": "Fixture evidence manually reviewed", "source_urls": ["https://example.org/source"],
                "reviewed_at": "2026-12-20T00:00:00Z", "observed_evidence": {"fixture": True},
            }},
        },
    }
    return entry


def portrait():
    return {"schema_version": 1, "qid": "Q12345", "status": "available",
            "reason": "verified fixture", "retrieved_at": "2026-12-28T00:00:00+00:00",
            "candidates": ["Ada.jpg"], "selected": {
                "file_title": "File:Ada.jpg", "commons_page_id": 12,
                "source_url": "https://upload.wikimedia.org/a.jpg",
                "thumbnail_url": "https://upload.wikimedia.org/a.jpg",
                "file_page_url": "https://commons.wikimedia.org/wiki/File:Ada.jpg",
                "creator": "A. Creator", "license_url": "https://creativecommons.org/licenses/by/4.0",
                "license_id": "CC-BY-4.0", "attribution": "A. Creator",
                "file_timestamp": "2020-01-01T00:00:00Z", "depicts": ["Q12345"],
            }}


def test_window_is_inclusive_at_thirty_days_and_today():
    assert evaluate_memorial_eligibility(record("2026-11-28"), today=date(2026, 12, 28))["eligible"]
    assert evaluate_memorial_eligibility(record("2026-12-28"), today=date(2026, 12, 28))["eligible"]
    old = evaluate_memorial_eligibility(record("2026-11-27"), today=date(2026, 12, 28))
    assert not old["eligible"] and "stale" in old["reasons"][0]


def test_future_and_conflicting_or_imprecise_evidence_are_rejected():
    future = evaluate_memorial_eligibility(record("2026-12-29"), today=date(2026, 12, 28))
    assert not future["eligible"] and "future" in future["reasons"][0]
    conflict_entry = record()
    conflict_entry["wikidata"]["death_date"] = "2026-12-11"
    assert "conflicts" in evaluate_memorial_eligibility(conflict_entry, today=date(2026, 12, 28))["reasons"][0]
    coarse = record()
    coarse["wikidata"]["death_time"].update(precision=9, precision_kind="year")
    assert "exact day" in evaluate_memorial_eligibility(coarse, today=date(2026, 12, 28))["reasons"][0]
    unreviewed = record()
    del unreviewed["wikidata"]["reviewed_life_dates"]
    assert "reviewed decision" in evaluate_memorial_eligibility(unreviewed, today=date(2026, 12, 28))["reasons"][0]


def test_historical_and_unaccepted_records_are_not_eligible():
    historical = evaluate_memorial_eligibility(record("1700-01-01"), today=date(2026, 12, 28))
    assert not historical["eligible"] and any("stale" in reason for reason in historical["reasons"])
    rejected = record()
    rejected["evaluation"]["status"] = "rejected"
    assert "not accepted" in evaluate_memorial_eligibility(rejected, today=date(2026, 12, 28))["reasons"][0]


def test_qid_bound_event_identity_and_sent_event_prevent_duplicates():
    entry = record()
    identity = memorial_event_id("Q12345")
    assert identity == memorial_event_id("Q12345")
    prior = [{"event_id": identity, "qid": "Q12345", "state": "sent", "death_date": "2026-12-09"}]
    result = evaluate_memorial_eligibility(entry, today=date(2026, 12, 28), existing_publications=prior)
    assert not result["eligible"] and any("already published" in reason for reason in result["reasons"])
    # Private notification state is deliberately not consulted for authorization.
    entry["recent_death_notifications"] = [{"state": "sent"}]
    assert evaluate_memorial_eligibility(entry, today=date(2026, 12, 28))["eligible"]


def test_memorial_text_escapes_title_summary_quote_and_keeps_source():
    entry = record()
    quote = {"text": "A & B", "source": {"work": "Work <One>", "year": "1940"}}
    text = format_memorial_text(entry, "2026-12-10", quote)
    assert "Ada &lt;Example&gt;" in text
    assert "A &amp; B" in text and "Work &lt;One&gt;" in text
    assert text.startswith(
        "<b>In memoriam</b>\n\n<b>Ada &lt;Example&gt; (1900–2026)</b>"
        "\nDied: 10 December 2026\n\n"
    )
    assert "Wikipedia article" in text and "Wikiquote" in text


class Resolver:
    def __init__(self, value):
        self.value = value
    def resolve(self, qid):
        assert qid == "Q12345"
        return deepcopy(self.value)


def image_download(metadata, folder):
    path = folder / "portrait.jpg"
    Image.new("RGB", (40, 50), "white").save(path, format="JPEG")
    blob = path.read_bytes()
    digest = hashlib.sha256(blob).hexdigest()
    canonical_path = folder / (digest + ".jpg")
    path.replace(canonical_path)
    return {"path": str(canonical_path), "sha256": digest,
            "mime": "image/jpeg", "byte_count": len(blob), "width": 40, "height": 50}


def test_valid_portrait_preview_uses_shared_attribution_and_verified_payload(tmp_path):
    entry = record()
    eligibility = evaluate_memorial_eligibility(entry, today=date(2026, 12, 28))
    preview = prepare_memorial_preview(entry, eligibility, None, Resolver(portrait()), tmp_path, download=image_download)
    assert preview["mode"] == "photo"
    assert preview["caption_html"] == (
        format_memorial_text(entry, "2026-12-10") + "\n\n" + preview["attribution_html"]
    )
    assert "A. Creator" in preview["attribution_html"]
    assert preview["payload"]["fingerprint"]
    media_path = tmp_path / preview["media"]["filename"]
    assert preview["media"]["sha256"] == hashlib.sha256(media_path.read_bytes()).hexdigest()


def test_missing_portrait_and_overlong_caption_keep_complete_text(tmp_path):
    entry = record()
    eligibility = evaluate_memorial_eligibility(entry, today=date(2026, 12, 28))
    missing = {"qid": "Q12345", "status": "absent", "reason": "no P18 claim"}
    preview = prepare_memorial_preview(entry, eligibility, None, Resolver(missing), tmp_path)
    assert preview["mode"] == "text" and preview["fallback_reason"] == "no P18 claim"
    assert preview["message_html"] == format_memorial_text(entry, "2026-12-10")
    entry["summary"]["text"] = "x" * 1200
    overflow = prepare_memorial_preview(entry, eligibility, None, Resolver(portrait()), tmp_path, download=image_download)
    assert overflow["mode"] == "text"
    assert overflow["fallback_reason"] == "complete memorial caption exceeds Telegram's limit"
    assert overflow["message_html"] == format_memorial_text(entry, "2026-12-10")


@pytest.mark.parametrize("metadata", [None, {"status": "available", "selected": [1]}])
def test_malformed_portrait_metadata_keeps_full_text(tmp_path, metadata):
    entry = record()
    eligibility = evaluate_memorial_eligibility(entry, today=date(2026, 12, 28))
    preview = prepare_memorial_preview(
        entry, eligibility, None, Resolver(metadata), tmp_path,
        download=lambda *_: pytest.fail("malformed metadata must never reach download"),
    )
    assert preview["mode"] == "text"
    assert preview["fallback_reason"].startswith("invalid portrait metadata")
    assert preview["message_html"] == format_memorial_text(entry, "2026-12-10")


def test_download_failure_is_text_fallback_and_preview_does_not_mutate_record(tmp_path):
    entry = record()
    before = deepcopy(entry)
    eligibility = evaluate_memorial_eligibility(entry, today=date(2026, 12, 28))
    def fail(*args):
        raise OSError("fixture download failure")
    preview = prepare_memorial_preview(entry, eligibility, None, Resolver(portrait()), tmp_path, download=fail)
    assert preview["mode"] == "text" and "download or validation failed" in preview["fallback_reason"]
    assert entry == before
