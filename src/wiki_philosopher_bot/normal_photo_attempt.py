"""Durable normal-post photo bundle helpers, independent of Telegram transport."""

import hashlib
import os
import re
import tempfile
import uuid
from pathlib import Path

from wiki_philosopher_bot.portrait_post_preview import (
    _content_fingerprint, _fingerprint, caption_length, portrait_credit,
    verify_preview_payload,
)
from wiki_philosopher_bot.portraits import validate_portrait


def destination_fingerprint(chat_id):
    if not isinstance(chat_id, str) or not chat_id.strip():
        raise ValueError("normal photo destination is missing")
    return hashlib.sha256(chat_id.encode("utf-8")).hexdigest()


def photo_bundle_path(media_root, attempt_id):
    try:
        identifier = str(uuid.UUID(str(attempt_id)))
    except (ValueError, AttributeError) as error:
        raise ValueError("photo attempt ID must be a UUID") from error
    if identifier != attempt_id:
        raise ValueError("photo attempt ID must be canonical")
    return Path(media_root) / identifier


def validate_photo_attempt(attempt):
    """Validate the additive photo payload without changing legacy attempts."""
    payload = attempt.get("photo")
    if not isinstance(payload, dict):
        return ["posting.attempts.photo must be an object"]
    errors = []
    if payload.get("version") != 1 or payload.get("mode") != "photo":
        errors.append("posting.attempts.photo must be a version 1 photo")
    if payload.get("title") != attempt.get("title"):
        errors.append("posting.attempts.photo title mismatch")
    if payload.get("quote_fingerprint") != attempt.get("quote_fingerprint"):
        errors.append("posting.attempts.photo quote mismatch")
    if payload.get("caption_html") != attempt.get("message_text"):
        errors.append("posting.attempts.photo caption mismatch")
    if payload.get("message_html") is not None or payload.get("parse_mode") != "HTML":
        errors.append("posting.attempts.photo formatting mismatch")
    if not isinstance(payload.get("destination"), str) or not re.fullmatch(r"[a-f0-9]{64}", payload["destination"]):
        errors.append("posting.attempts.photo destination identity missing")
    try:
        if payload["fingerprint"] != _fingerprint(payload) or payload["content_fingerprint"] != _content_fingerprint(payload):
            errors.append("posting.attempts.photo fingerprint mismatch")
        if caption_length(payload["caption_html"]) > 1024:
            errors.append("posting.attempts.photo caption exceeds Telegram limit")
        if payload["attribution_html"] != portrait_credit(payload["portrait"]["selected"]):
            errors.append("posting.attempts.photo attribution mismatch")
        if validate_portrait(payload["portrait"], payload["qid"]):
            errors.append("posting.attempts.photo portrait metadata invalid")
        if not payload["caption_html"].endswith("\n\n" + payload["attribution_html"]):
            errors.append("posting.attempts.photo credit absent from caption")
    except (KeyError, TypeError, ValueError, AttributeError):
        errors.append("posting.attempts.photo payload is malformed")
    return errors


def verify_photo_bundle(attempt, media_root, chat_id):
    """Return exact frozen image bytes only after destination and bundle checks."""
    errors = validate_photo_attempt(attempt)
    if errors:
        raise ValueError("; ".join(errors))
    if destination_fingerprint(chat_id) != attempt["photo"]["destination"]:
        raise ValueError("frozen photo destination mismatch")
    return verify_preview_payload(attempt["photo"], photo_bundle_path(media_root, attempt["attempt_id"]))


def freeze_photo_bundle(preview, asset_directory, media_root, attempt_id):
    """Copy validated preview bytes to an immutable directory before DB append."""
    root = Path(media_root)
    root.mkdir(parents=True, exist_ok=True)
    destination = photo_bundle_path(root, attempt_id)
    if destination.exists():
        raise ValueError("photo bundle already exists")
    temporary = Path(tempfile.mkdtemp(prefix=".photo-pending-", dir=str(root)))
    try:
        media = preview["payload"]["media"]
        filename = media["filename"]
        source = Path(asset_directory) / filename
        data = source.read_bytes()
        with (temporary / filename).open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        verify_preview_payload(preview["payload"], temporary)
        directory_descriptor = os.open(str(temporary), os.O_RDONLY)
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
        os.replace(str(temporary), str(destination))
        descriptor = os.open(str(root), os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        return destination
    finally:
        if temporary.exists():
            for path in temporary.iterdir():
                path.unlink()
            temporary.rmdir()
