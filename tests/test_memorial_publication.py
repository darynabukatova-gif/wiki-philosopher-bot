from contextlib import closing
from datetime import datetime, timedelta, timezone
import shutil

import pytest

from test_memorial_preview import Resolver, image_download, portrait, record
from wiki_philosopher_bot import memorial_publication as outbox
from wiki_philosopher_bot.telegram_bot import TelegramResult

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
CHAT = "1234"
SUCCESS = TelegramResult(True, None, None, "confirmed_success", 35)


def prepare(db, entry, selected=None):
    _, binding, _ = outbox.review(entry, CHAT, NOW)
    return outbox.prepare(
        db, entry, CHAT, outbox.review_authorization(binding, NOW),
        Resolver(selected or {"status": "absent", "reason": "fixture"}), now=NOW,
        reviewed_at=NOW, download=image_download)


def dispatch(db, key, entry, **kwargs):
    manifest = outbox.inspect(db, key)["manifest"]
    params = dict(confirm=outbox._json_fingerprint(manifest), now=NOW,
                  text_sender=lambda *_: SUCCESS, photo_sender=lambda *_: SUCCESS)
    params.update(kwargs)
    chat = params.pop("chat", CHAT)
    return outbox.dispatch(db, key, entry, chat, "mock", **params)


@pytest.mark.parametrize("photo", [False, True])
def test_replacement_runner_and_duplicate(tmp_path, photo):
    entry = record()
    entry["posting"] = {"attempts": [{"state": "unknown"}]}
    entry["recent_death_notifications"] = [{"state": "sent"}]
    original = repr(entry)
    path = tmp_path / "store"
    with closing(outbox.connect(path, create=True)) as db:
        key = prepare(db, entry, portrait() if photo else None)
        with pytest.raises(ValueError, match="already exists"):
            prepare(db, record("2026-12-11"))
    fresh = tmp_path / "fresh"
    shutil.copyfile(path, fresh)
    with closing(outbox.connect(fresh)) as db:
        manifest = outbox.inspect(db, key)["manifest"]
        assert manifest["payload"]["mode"] == ("photo" if photo else "text")
        assert dispatch(db, key, entry) == "sent"
        assert outbox.inspect(db, key)["history"][-1]["message_id"] == 35
        with pytest.raises(ValueError):
            dispatch(db, key, entry)
    assert repr(entry) == original


@pytest.mark.parametrize("change", ["expired", "destination", "corrected", "missing", "conflict", "corrupt"])
def test_dispatch_guards(tmp_path, change):
    entry = record()
    with closing(outbox.connect(tmp_path / "store", create=True)) as db:
        key = prepare(db, entry, portrait())
        kwargs = dict(photo_sender=lambda *_: pytest.fail("unexpected send"))
        if change == "expired":
            kwargs["now"] = NOW + timedelta(hours=24)
        elif change == "destination":
            kwargs["chat"] = "5678"
        elif change == "corrected":
            entry = record("2026-12-11")
        elif change == "missing":
            entry["wikidata"].pop("death_time")
        elif change == "conflict":
            entry["wikidata"]["death_date"] = "2026-12-11"
        elif change == "corrupt":
            with db:
                db.execute("UPDATE memorial SET image=?", (b"bad",))
        with pytest.raises(ValueError):
            dispatch(db, key, entry, **kwargs)
        assert db.execute("SELECT state FROM memorial").fetchone()[0] == "pending"


def test_uncertainty_and_recovery(tmp_path):
    entry = record()
    path = tmp_path / "store"
    with closing(outbox.connect(path, create=True)) as db:
        key = prepare(db, entry)

        def interrupted(*args):
            with closing(outbox.connect(path)) as other:
                assert outbox.inspect(other, key)["state"] == "unknown"
                with pytest.raises(BlockingIOError):
                    dispatch(other, key, entry)
            raise RuntimeError("interrupted")

        with pytest.raises(RuntimeError):
            dispatch(db, key, entry, text_sender=interrupted)
        with pytest.raises(ValueError):
            outbox.reconcile(db, key, "retry", "unsafe", NOW)
        outbox.reconcile(db, key, "mark-sent", "verified private delivery", NOW, 35)
        assert outbox.inspect(db, key)["state"] == "sent"


def test_definite_rejection_and_exact_retry(tmp_path):
    entry = record()
    with closing(outbox.connect(tmp_path / "store", create=True)) as db:
        key = prepare(db, entry)
        manifest = outbox.inspect(db, key)["manifest"]
        rejected = TelegramResult(False, None, None, "definite_rejection")
        assert dispatch(db, key, entry, text_sender=lambda *_: rejected) == "failed"
        outbox.reconcile(db, key, "retry", "verified rejection", NOW)
        assert outbox.inspect(db, key)["manifest"] == manifest
        assert dispatch(db, key, entry, text_sender=lambda *_: TelegramResult(False, None, None)) == "unknown"
        outbox.reconcile(db, key, "cancel", "inspected destination", NOW)
        assert outbox.inspect(db, key)["state"] == "cancelled"


def test_stale_and_expired_preparation(tmp_path):
    with closing(outbox.connect(tmp_path / "store", create=True)) as db:
        with pytest.raises(ValueError, match="stale"):
            prepare(db, record("2026-01-01"))
        entry = record()
        _, binding, _ = outbox.review(entry, CHAT, NOW)
        with pytest.raises(ValueError, match="authorization"):
            outbox.prepare(db, entry, CHAT, outbox.review_authorization(binding, NOW),
                           None, now=NOW + timedelta(days=1), reviewed_at=NOW)


@pytest.mark.parametrize(("status", "body", "state"), [
    (400, {"ok": False, "error_code": 400}, "failed"),
    (400, {"error": "proxy response"}, "unknown"),
    (502, {"ok": False, "error_code": 502}, "unknown"),
    (302, {}, "unknown"),
    (200, {"ok": True, "result": {"message_id": 35}}, "sent"),
])
def test_transport_envelope(tmp_path, monkeypatch, status, body, state):
    calls = []

    class Response:
        status_code = status

        def json(self):
            return body

        def raise_for_status(self):
            assert status == 200

    def post(url, **kwargs):
        calls.append(url.rsplit("/", 1)[-1])
        assert kwargs["allow_redirects"] is False
        return Response()

    monkeypatch.setattr(outbox.requests, "post", post)
    entry = record()
    with closing(outbox.connect(tmp_path / "store", create=True)) as db:
        key = prepare(db, entry)
        assert dispatch(db, key, entry, text_sender=outbox._send_text) == state
        assert calls == ["sendMessage"]


def test_day_precision_with_range_is_not_exact_for_dispatch():
    entry = record()
    entry["wikidata"]["death_time"]["qualifiers"] = {"P1319": {}}
    with pytest.raises(ValueError, match="qualified as uncertain"):
        outbox.review(entry, CHAT, NOW)
