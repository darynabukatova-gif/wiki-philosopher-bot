"""Manual memorial outbox. Each transaction checkpoints a single independent store."""
from contextlib import contextmanager
import fcntl
import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from .channel_publication_outbox import _json_fingerprint
from .memorial_preview import evaluate_memorial_eligibility, prepare_memorial_preview
from .normal_photo_attempt import destination_fingerprint
from .portrait_post_preview import verify_preview_payload
from .portraits import download_portrait
from .presentation import select_quote_for_post
from .telegram_bot import send_message_to_chat, send_photo_to_chat


def review(entry, chat, now):
    if not re.fullmatch(r"-?[1-9][0-9]*", chat):
        raise ValueError("use the stable numeric Telegram destination ID")
    decision = evaluate_memorial_eligibility(entry, today=now)
    if not decision["eligible"]:
        raise ValueError(", ".join(decision["reasons"]))
    wd = entry["wikidata"]
    source = wd["death_time"]
    year = int(wd["death_date"][:4])
    if (source.get("rank") == "deprecated"
            or {"P1319", "P1326"}.intersection(source.get("qualifiers") or {})
            or (source.get("qualifier_entity_ids") or {}).get("P1480") == "Q5727902"
            or source.get("year", year) != year):
        raise ValueError("retained P570 evidence is deprecated, qualified as uncertain, or inconsistent")
    evidence = {k: wd.get(k) for k in (
        "death_time", "death_date", "death_year", "reviewed_life_dates",
        "reviewed_life_date_display", "reviewed_life_date_activity")}
    binding = dict(event_id=decision["event_id"], qid=decision["qid"],
                   destination=destination_fingerprint(chat), evidence=evidence)
    return decision, binding, _json_fingerprint(binding)


def connect(path, *, create=False, readonly=False):
    if create:
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
    mode = "ro" if readonly else "rwc" if create else "rw"
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=" + mode, uri=True)
    db.row_factory = sqlite3.Row
    if not readonly:
        db.execute("PRAGMA synchronous=FULL")
    if create:
        db.execute("""CREATE TABLE IF NOT EXISTS memorial (
            event TEXT, destination TEXT, manifest TEXT NOT NULL, image BLOB,
            state TEXT NOT NULL, history TEXT NOT NULL, PRIMARY KEY(event,destination))""")
    return db


def review_authorization(binding, reviewed_at):
    return _json_fingerprint(dict(binding=binding, reviewed_at=reviewed_at.isoformat()))


def prepare(db, entry, chat, authorization, resolver, *, now, reviewed_at, download=download_portrait):
    decision, binding, _ = review(entry, chat, now)
    if (not reviewed_at <= now < reviewed_at + timedelta(hours=24)
            or authorization != review_authorization(binding, reviewed_at)):
        raise ValueError("authorization differs from reviewed event")
    quote = select_quote_for_post(entry, None, None, None, None, None,
                                  chooser=lambda items, **kwargs: items[:1])
    with tempfile.TemporaryDirectory() as tmp:
        preview = prepare_memorial_preview(entry, decision, quote, resolver, Path(tmp),
                                           download=download, destination=binding["destination"])
        payload = preview["payload"]
        image = verify_preview_payload(payload, tmp)
    manifest = dict(version=1, binding=binding, authorization=authorization, payload=payload,
                    authorized_at=reviewed_at.isoformat(), expires=(reviewed_at + timedelta(hours=24)).isoformat())
    key = (binding["event_id"], binding["destination"])
    try:
        with db:
            db.execute("INSERT INTO memorial VALUES (?,?,?,?,?,?)",
                       (*key, json.dumps(manifest), image, "pending", "[]"))
    except sqlite3.IntegrityError as exc:
        raise ValueError("memorial already exists for this event and destination") from exc
    return key


def inspect(db, key):
    row = db.execute("SELECT * FROM memorial WHERE event=? AND destination=?", key).fetchone()
    if row is None:
        raise ValueError("unknown memorial or destination")
    manifest = json.loads(row["manifest"])
    binding = manifest["binding"]
    payload = manifest["payload"]
    reviewed_at = datetime.fromisoformat(manifest["authorized_at"])
    if (manifest["version"] != 1
            or datetime.fromisoformat(manifest["expires"]) != reviewed_at + timedelta(hours=24) or (binding["event_id"], binding["destination"]) != key
            or payload["qid"] != binding["qid"] or payload["destination"] != key[1]
            or review_authorization(binding, reviewed_at)
            != manifest["authorization"]):
        raise ValueError("invalid memorial binding")
    with tempfile.TemporaryDirectory() as tmp:
        if payload["mode"] == "photo":
            media = payload["media"]
            filename = media["filename"]
            if not re.fullmatch(r"[a-f0-9]{64}\.(jpg|png)", filename) or row["image"] is None:
                raise ValueError("invalid memorial media")
            (Path(tmp) / filename).write_bytes(row["image"])
        elif row["image"] is not None:
            raise ValueError("unexpected memorial media")
        verify_preview_payload(payload, tmp)
    return dict(manifest=manifest, state=row["state"], history=json.loads(row["history"]))


def _transition(db, key, previous, state, note, now, message_id=None):
    if not note.strip():
        raise ValueError("transition requires a note")
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT state,history FROM memorial WHERE event=? AND destination=?", key).fetchone()
        if row is None or row["state"] not in previous:
            raise ValueError("memorial state changed or transition forbidden")
        history = json.loads(row["history"])
        history.append(dict(previous=row["state"], state=state, note=note,
                            at=now.isoformat(), message_id=message_id))
        db.execute("UPDATE memorial SET state=?,history=? WHERE event=? AND destination=?",
                   (state, json.dumps(history), *key))


@contextmanager
def _dispatch_lock(db):
    path = db.execute("PRAGMA database_list").fetchone()[2]
    with open(path + ".lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _telegram_post(url, **kwargs):
    response = requests.post(url, allow_redirects=False, **kwargs)
    try:
        body = response.json()
    except ValueError:
        raise requests.RequestException("invalid Telegram response") from None
    if isinstance(body, dict) and body.get("ok") is False and (
            type(body.get("error_code")) is int and 400 <= body["error_code"] < 500
            and 400 <= response.status_code < 500):
        # The shared sender calls raise_for_status before reading the envelope.
        class Rejection:
            def raise_for_status(self):
                pass

            def json(self):
                return body
        return Rejection()
    if not (response.status_code == 200 and isinstance(body, dict) and body.get("ok") is True):
        raise requests.RequestException("unconfirmed Telegram response")
    return response


def _send_text(*args):
    return send_message_to_chat(*args, post=_telegram_post)


def _send_photo(*args):
    return send_photo_to_chat(*args, post=_telegram_post)


def dispatch(db, key, entry, chat, token, *, confirm, now,
             text_sender=_send_text, photo_sender=_send_photo, checkpoint=None):
    with _dispatch_lock(db):
        return _dispatch(db, key, entry, chat, token, confirm, now, text_sender,
                         photo_sender, checkpoint)


def _dispatch(db, key, entry, chat, token, confirm, now, text_sender, photo_sender,
              checkpoint):
    record = inspect(db, key)
    manifest = record["manifest"]
    _, binding, _ = review(entry, chat, now)
    if (not token or confirm != _json_fingerprint(manifest) or binding != manifest["binding"]
            or not datetime.fromisoformat(manifest["authorized_at"]) <= now < datetime.fromisoformat(manifest["expires"])):
        raise ValueError("review, destination, dispatch confirmation or authorization time mismatch")
    payload = manifest["payload"]
    image = db.execute("SELECT image FROM memorial WHERE event=? AND destination=?", key).fetchone()[0]
    # Commit the ambiguity barrier before entering transport, even on abrupt process exit.
    _transition(db, key, ("pending",), "unknown", "dispatch entered", now)
    if checkpoint is not None:
        checkpoint("unknown")
    url = "https://api.telegram.org/bot" + token
    if image is None:
        result = text_sender(payload["message_html"], url + "/sendMessage", chat)
    else:
        result = photo_sender(image, payload["media"]["filename"], payload["caption_html"],
                              url + "/sendPhoto", chat)
    if (result.outcome == "confirmed_success" and result.ok and
            type(result.message_id) is int and result.message_id > 0):
        state = "sent"
    elif result.outcome in ("definite_rejection", "definite_failure") and not result.ok:
        state = "failed"
    else:
        return "unknown"
    _transition(db, key, ("unknown",), state, "Telegram result", now, result.message_id)
    if checkpoint is not None:
        checkpoint(state)
    return state


def reconcile(db, key, action, note, now, message_id=None):
    with _dispatch_lock(db):
        _reconcile(db, key, action, note, now, message_id)


def _reconcile(db, key, action, note, now, message_id):
    if action == "mark-sent" and type(message_id) is int and message_id > 0:
        _transition(db, key, ("unknown",), "sent", note, now, message_id)
    elif action == "retry":
        _transition(db, key, ("failed",), "pending", note, now)
    elif action == "cancel":
        _transition(db, key, ("pending", "failed", "unknown"), "cancelled", note, now)
    else:
        raise ValueError("invalid reconciliation or missing verified message ID")
