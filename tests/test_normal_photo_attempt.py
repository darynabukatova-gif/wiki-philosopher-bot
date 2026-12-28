"""Disposable integration checks for durable normal photo publication."""

import shutil
import threading
from pathlib import Path

import pytest

from test_portraits import responses, resolver, claim
from test_portrait_post_preview import fake_download
from test_posting_outbox import NOW, postable_entry, write_database, prepare
from wiki_philosopher_bot import cache
from wiki_philosopher_bot.database_schema import validate_posting_attempt
from wiki_philosopher_bot.normal_photo_attempt import verify_photo_bundle
from wiki_philosopher_bot.posting_outbox import dispatch_posting_attempt
from wiki_philosopher_bot.telegram_bot import TelegramResult

ATTEMPT_ID = "74b0174f-715c-48af-a0a5-75acbd2dc59b"
CHAT = "-1001234567890"


def setup_post(tmp_path, claims=None, summary="Brief biography."):
    record = postable_entry()
    record["wikidata"]["qid"] = "Q1"
    record["summary"]["text"] = summary
    database = {record["title"]: record}
    write_database(tmp_path, database)
    batch = responses.__wrapped__()
    if claims == "missing":
        batch[0]["entities"]["Q1"]["claims"] = {}
    if claims == "ambiguous":
        batch[0]["entities"]["Q1"]["claims"]["P18"].append(claim("Other.jpg"))
    return database, resolver(batch)


def prepare_photo(database, tmp_path, portrait_resolver, **kwargs):
    return prepare(
        database, tmp_path, attempt_id=ATTEMPT_ID,
        photo_enabled=True, photo_chat_id=CHAT,
        photo_media_root=tmp_path / "normal-post-media",
        portrait_resolver=portrait_resolver,
        photo_download=fake_download,
        **kwargs,
    )


def dispatch(database, folder, sender, chat=CHAT, media_root=None):
    return dispatch_posting_attempt(
        database, ATTEMPT_ID, threading.Lock(), str(folder), "database.jsonl",
        send=lambda text: pytest.fail("photo attempt used text sender"),
        send_photo=sender,
        photo_settings=("https://api.telegram.org/botfixture/sendPhoto", chat),
        photo_media_root=media_root or folder / "normal-post-media",
    )


def test_prepare_and_restart_from_copied_checkout(tmp_path):
    database, portrait = setup_post(tmp_path)
    result = prepare_photo(database, tmp_path, portrait)
    assert result.ok and not result.telegram_called
    attempt = database["Ada Lovelace"]["posting"]["attempts"][-1]
    assert attempt["photo"]["mode"] == "photo"
    assert not validate_posting_attempt(attempt)
    assert verify_photo_bundle(attempt, tmp_path / "normal-post-media", CHAT)

    fresh = tmp_path / "fresh"
    fresh.mkdir()
    shutil.copy2(tmp_path / "database.jsonl", fresh / "database.jsonl")
    shutil.copytree(tmp_path / "normal-post-media", fresh / "normal-post-media")
    recovered = cache.load_database("database.jsonl", str(fresh))
    calls = []
    def sender(data, filename, caption, url, chat):
        calls.append((data, filename, caption, url, chat))
        return TelegramResult(True, {}, None, "confirmed_success", message_id=45)
    outcome = dispatch(recovered, fresh, sender)
    assert outcome.ok and outcome.ending_state == "sent"
    assert len(calls) == 1 and calls[0][2] == attempt["message_text"]
    assert calls[0][1] == attempt["photo"]["media"]["filename"]
    assert recovered["Ada Lovelace"]["posting"]["has_been_posted"]
    assert not dispatch(recovered, fresh, sender).ok
    assert len(calls) == 1


@pytest.mark.parametrize("case", ["missing", "ambiguous", "overlong", "failed_download"])
def test_prepare_falls_back_to_legacy_text(tmp_path, case):
    database, portrait = setup_post(
        tmp_path, claims=case if case in ("missing", "ambiguous") else None,
        summary="x" * 1200 if case == "overlong" else "Brief biography.",
    )
    kwargs = {}
    if case == "failed_download":
        def failed(*args):
            raise ValueError("bad bytes")
        kwargs["photo_download"] = failed
    # The helper's default download can be overridden directly.
    if kwargs:
        result = prepare(database, tmp_path, attempt_id=ATTEMPT_ID,
                         photo_enabled=True, photo_chat_id=CHAT,
                         photo_media_root=tmp_path / "normal-post-media",
                         portrait_resolver=portrait, **kwargs)
    else:
        result = prepare_photo(database, tmp_path, portrait)
    assert result.ok
    attempt = database["Ada Lovelace"]["posting"]["attempts"][-1]
    assert "photo" not in attempt
    assert not (tmp_path / "normal-post-media" / ATTEMPT_ID).exists()


@pytest.mark.parametrize("damage", ["missing", "corrupt", "destination"])
def test_photo_preflight_rejects_bad_bundle_without_network(tmp_path, damage):
    database, portrait = setup_post(tmp_path)
    assert prepare_photo(database, tmp_path, portrait).ok
    attempt = database["Ada Lovelace"]["posting"]["attempts"][-1]
    media = tmp_path / "normal-post-media" / ATTEMPT_ID / attempt["photo"]["media"]["filename"]
    if damage == "missing":
        media.unlink()
    if damage == "corrupt":
        media.write_bytes(b"corrupt")
    result = dispatch(database, tmp_path, lambda *args: pytest.fail("unexpected Telegram call"),
                      chat="other" if damage == "destination" else CHAT)
    assert not result.ok and not result.telegram_called
    assert database["Ada Lovelace"]["posting"]["attempts"][-1]["state"] == "pending"


@pytest.mark.parametrize("outcome,state", [
    ("definite_rejection", "failed"), ("ambiguous", "unknown"),
])
def test_photo_outcome_is_durable_and_not_automatically_retried(tmp_path, outcome, state):
    database, portrait = setup_post(tmp_path)
    assert prepare_photo(database, tmp_path, portrait).ok
    sent = []
    def sender(*args):
        sent.append(args)
        return TelegramResult(False, {}, "telegram_error", outcome)
    result = dispatch(database, tmp_path, sender)
    assert result.ending_state == state and len(sent) == 1
    assert not dispatch(database, tmp_path, sender).ok
    assert len(sent) == 1


def test_feature_disabled_keeps_exact_legacy_attempt(tmp_path):
    database, portrait = setup_post(tmp_path)
    result = prepare(database, tmp_path, attempt_id=ATTEMPT_ID)
    assert result.ok
    attempt = database["Ada Lovelace"]["posting"]["attempts"][-1]
    assert "photo" not in attempt
    assert not (tmp_path / "normal-post-media").exists()


def test_photo_prepare_checkpoint_failure_never_calls_telegram(tmp_path, monkeypatch):
    database, portrait = setup_post(tmp_path)
    import wiki_philosopher_bot.posting_outbox as outbox
    monkeypatch.setattr(outbox, "append_posting_attempt", lambda *a, **k: (_ for _ in ()).throw(OSError("checkpoint failed")))
    result = prepare_photo(database, tmp_path, portrait)
    assert not result.ok and result.error_kind == "persistence_error"
    assert not database["Ada Lovelace"]["posting"].get("attempts")
    # The unreferenced asset remains available for diagnosis and safe manual cleanup.
    assert (tmp_path / "normal-post-media" / ATTEMPT_ID).is_dir()


def test_photo_success_before_terminal_persistence_failure_requires_reconciliation(tmp_path, monkeypatch):
    database, portrait = setup_post(tmp_path)
    assert prepare_photo(database, tmp_path, portrait).ok
    import wiki_philosopher_bot.posting_outbox as outbox
    monkeypatch.setattr(outbox, "_persist_terminal_attempt", lambda *a, **k: (_ for _ in ()).throw(OSError("storage failed")))
    calls = []
    def sender(*args):
        calls.append(args)
        return TelegramResult(True, {}, None, "confirmed_success", message_id=45)
    result = dispatch(database, tmp_path, sender)
    assert result.manual_reconciliation_required and result.ending_state == "pending"
    assert len(calls) == 1
    assert database["Ada Lovelace"]["posting"]["attempts"][-1]["state"] == "pending"


def test_explicit_retry_preserves_original_photo_and_destination(tmp_path):
    database, portrait = setup_post(tmp_path)
    assert prepare_photo(database, tmp_path, portrait).ok
    prior = database["Ada Lovelace"]["posting"]["attempts"][-1]
    result = dispatch(database, tmp_path,
                      lambda *args: TelegramResult(False, {}, "telegram_error", "definite_rejection"))
    assert result.ending_state == "failed"
    import wiki_philosopher_bot.posting_outbox as outbox
    closed = outbox.reconcile_posting_attempt(
        database, ATTEMPT_ID, "authorize_retry", threading.Lock(), str(tmp_path),
        "database.jsonl", note="Operator confirmed Telegram rejection.", now=NOW,
    )
    assert closed.ok
    retry_id = "9f1fb87f-65cc-4fb9-96dc-66c133782a45"
    retry = outbox.prepare_authorized_photo_retry(
        database, "Ada Lovelace", ATTEMPT_ID, threading.Lock(), str(tmp_path),
        "database.jsonl", CHAT, new_attempt_id=retry_id, now=NOW,
    )
    assert retry.ok
    current = database["Ada Lovelace"]["posting"]["attempts"][-1]
    assert current["photo_retry_of"] == ATTEMPT_ID
    assert current["photo"] == prior["photo"]
    assert current["message_text"] == prior["message_text"]
    assert current["message_fingerprint"] == prior["message_fingerprint"]
    assert verify_photo_bundle(current, tmp_path / "normal-post-media", CHAT)
    with pytest.raises(ValueError, match="requires the latest"):
        outbox.prepare_authorized_photo_retry(
            database, "Ada Lovelace", ATTEMPT_ID, threading.Lock(), str(tmp_path),
            "database.jsonl", CHAT, new_attempt_id=str(__import__('uuid').uuid4()), now=NOW,
        )


@pytest.mark.parametrize("response,expected", [
    ({"ok": True, "result": {"message_id": 9}}, "confirmed_success"),
    ({"ok": False, "description": "rejected"}, "definite_rejection"),
    ({"ok": True, "result": {}}, "ambiguous"),
])
def test_single_photo_transport_classifies_mocked_responses(response, expected):
    from wiki_philosopher_bot.telegram_bot import send_photo_to_chat
    class MockResponse:
        def raise_for_status(self):
            pass
        def json(self):
            return response
    calls = []
    def post(url, data, files, timeout):
        calls.append((url, data, files, timeout))
        return MockResponse()
    result = send_photo_to_chat(b"photo", "portrait.jpg", "<b>Caption</b>",
                                "https://api.telegram.org/botfixture/sendPhoto", CHAT, post=post)
    assert result.outcome == expected and len(calls) == 1
    assert calls[0][1]["parse_mode"] == "HTML"
    assert calls[0][1]["caption"] == "<b>Caption</b>"
    assert calls[0][2]["photo"][1] == b"photo"


def test_frozen_photo_dispatch_survives_disabled_preparation_setting(tmp_path, monkeypatch):
    database, portrait = setup_post(tmp_path)
    assert prepare_photo(database, tmp_path, portrait).ok
    monkeypatch.delenv("ENABLE_NORMAL_PHOTO_POSTS", raising=False)
    calls = []
    def sender(*args):
        calls.append(args)
        return TelegramResult(True, {}, None, "confirmed_success", message_id=91)
    result = dispatch(database, tmp_path, sender)
    assert result.ok and len(calls) == 1
