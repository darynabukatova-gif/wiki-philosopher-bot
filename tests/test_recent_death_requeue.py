from datetime import datetime, timezone
import copy

import wiki_philosopher_bot.recent_death_requeue as requeue
from wiki_philosopher_bot.recent_death_outbox import format_recent_death_notification
from wiki_philosopher_bot.database_schema import (
    make_empty_database_entry, make_pending_recent_death_notification,
    transition_recent_death_notification,
)


def database(state="cancelled"):
    entry = make_empty_database_entry("Nino Cocchiarella")
    entry["wikidata"].update({"status": "available", "qid": "Q1", "death_date": "2026-10-27"})
    entry["evaluation"]["status"] = "accepted"
    event = make_pending_recent_death_notification("Nino Cocchiarella", "Q1", "2026-10-27", "old", notification_id="old", now=datetime(2026, 10, 28, tzinfo=timezone.utc))
    if state == "cancelled": event = transition_recent_death_notification(event, "cancelled", resolution_note="verified absent")
    elif state == "sent": event = transition_recent_death_notification(event, state, telegram_message_id=1)
    elif state != "pending": event = transition_recent_death_notification(event, state, error_kind="transport_ambiguous", error_summary="ambiguous")
    entry["recent_death_notifications"] = [event]
    return {entry["title"]: entry}


def configure_success(monkeypatch):
    class Backup: created=True; error_reason=None
    monkeypatch.setattr(requeue, "create_database_backup", lambda *a, **k: Backup())
    monkeypatch.setattr(requeue, "rewrite_database", lambda *a, **k: None)


def test_cancelled_creates_new_pending_and_preserves_old(monkeypatch, tmp_path):
    value = database(); original = copy.deepcopy(value)
    backups = []
    class Backup: created=True; error_reason=None
    monkeypatch.setattr(requeue, "create_database_backup", lambda *a, **k: backups.append(k) or Backup())
    monkeypatch.setattr(requeue, "rewrite_database", lambda *a, **k: None)
    result = requeue.requeue_cancelled_recent_death_notification(value, "old", "verified absent", str(tmp_path), object())
    assert result.ok and result.notification_id != "old" and result.telegram_called is False
    assert result.source_notification_id == "old" and len(backups) == 1
    old, new = value["Nino Cocchiarella"]["recent_death_notifications"]
    assert old == original["Nino Cocchiarella"]["recent_death_notifications"][0]
    assert new["state"] == "pending" and new["death_date"] == old["death_date"]
    assert new["message_text"] == format_recent_death_notification(value["Nino Cocchiarella"], "2026-10-27")


def test_only_cancelled_source_is_eligible(monkeypatch, tmp_path):
    for state in ("pending", "failed", "unknown", "sent"):
        value = database(state)
        result = requeue.requeue_cancelled_recent_death_notification(value, "old", "note", str(tmp_path), object())
        assert not result.ok and result.error_kind == "invalid_state"


def test_global_unresolved_and_repeat_block_without_backup(monkeypatch, tmp_path):
    value = database(); pending = make_pending_recent_death_notification("Nino Cocchiarella", "Q1", "2026-10-28", "pending")
    value["Nino Cocchiarella"]["recent_death_notifications"].append(pending)
    monkeypatch.setattr(requeue, "create_database_backup", lambda *a, **k: (_ for _ in ()).throw(AssertionError("backup")))
    assert requeue.requeue_cancelled_recent_death_notification(value, "old", "note", str(tmp_path), object()).error_kind == "unresolved_blocker"


def test_sent_same_death_blocks(monkeypatch, tmp_path):
    value = database(); sent = make_pending_recent_death_notification("Nino Cocchiarella", "Q1", "2026-10-27", "sent")
    sent = transition_recent_death_notification(sent, "sent", telegram_message_id=1)
    value["Nino Cocchiarella"]["recent_death_notifications"].append(sent)
    assert requeue.requeue_cancelled_recent_death_notification(value, "old", "note", str(tmp_path), object()).error_kind == "already_sent"
