"""Experimental preparation and verification of normal-post preview payloads."""

import hashlib
import re
from copy import deepcopy
from html import escape
from pathlib import Path
from xml.etree import ElementTree

import requests
from PIL import Image

from wiki_philosopher_bot.channel_publication_outbox import (
    _json_fingerprint, source_payload_fingerprint,
)
from wiki_philosopher_bot.config import TELEGRAM_CAPTION_MAX_LENGTH
from wiki_philosopher_bot.portraits import (
    download_portrait, validate_portrait, validate_portrait_image,
)
from wiki_philosopher_bot.presentation import prepare_philosopher_message, telegram_message_fits_limit

MAX_ASSET_BYTES = 5_000_000


def caption_length(caption):
    """Count UTF-16 units after parsing the renderer's supported HTML subset."""
    # Telegram supports four named entities and numeric entities.
    if re.search(r"&(?!(?:lt|gt|amp|quot|#[0-9]+|#x[0-9a-fA-F]+);)", caption):
        raise ValueError("unsupported HTML entity")
    # Reject comments, declarations, processing instructions and unsupported tags.
    tags = r'</?(?:b|i)>|</a>|<a href="[^"<>]+">'
    if re.search(r"[<>]", re.sub(tags, "", caption)):
        raise ValueError("unsupported caption HTML")
    try:
        root = ElementTree.fromstring("<caption>" + caption + "</caption>")
    except ElementTree.ParseError as exc:
        raise ValueError("invalid caption HTML") from exc
    for node in root.iter("a"):
        if list(node) or not re.fullmatch(r"https://[^\s<>]+", node.attrib["href"]):
            raise ValueError("invalid caption link")
    return len("".join(root.itertext()).encode("utf-16-le")) // 2


def portrait_credit(selected):
    artist = selected["creator"]
    credit = selected["attribution"]
    if credit != artist and not credit.startswith(artist + " · "):
        credit = artist + " · " + credit
    return (
        'Image: {} · <a href="{}">{}</a> · <a href="{}">Wikimedia Commons</a>'
        .format(escape(credit), escape(selected["license_url"]),
                escape(selected["license_id"]), escape(selected["file_page_url"]))
    )


def _fingerprint(payload):
    return _json_fingerprint({key: value for key, value in payload.items() if key != "fingerprint"})


def _content_fingerprint(payload):
    if payload["mode"] == "text":
        return source_payload_fingerprint(message_html=payload["message_html"])
    return source_payload_fingerprint(payload["caption_html"], [payload["media"]])


def verify_preview_payload(payload, asset_dir=None):
    """Check frozen preview integrity and return the exact verified photo bytes."""
    if (payload["version"] != 1 or payload["mode"] not in ("text", "photo")
            or payload["parse_mode"] != "HTML"
            or payload["fingerprint"] != _fingerprint(payload)
            or payload["content_fingerprint"] != _content_fingerprint(payload)
            or not isinstance(payload["destination"], str) or not payload["destination"].strip()):
        raise ValueError("invalid frozen preview or fingerprint mismatch")
    if payload["mode"] == "text":
        if (not payload["message_html"] or not telegram_message_fits_limit(payload["message_html"])
                or any(payload[key] is not None
                       for key in ("caption_html", "media", "attribution_html", "portrait"))):
            raise ValueError("invalid frozen text payload")
        return None

    portrait = payload["portrait"]
    if portrait["status"] != "available" or validate_portrait(portrait, payload["qid"]):
        raise ValueError("invalid frozen portrait metadata")
    credit = portrait_credit(portrait["selected"])
    if (payload["message_html"] is not None or payload["attribution_html"] != credit
            or not payload["caption_html"].endswith("\n\n" + credit)
            or caption_length(payload["caption_html"]) > TELEGRAM_CAPTION_MAX_LENGTH):
        raise ValueError("invalid frozen portrait caption")
    media = payload["media"]
    extension = {"image/jpeg": ".jpg", "image/png": ".png"}.get(media["mime"])
    if (not extension or not re.fullmatch(r"[a-f0-9]{64}", media["sha256"])
            or media["filename"] != media["sha256"] + extension
            or media["kind"] != "portrait" or media["position"] != 1):
        raise ValueError("invalid frozen portrait asset identity")
    path = Path(asset_dir) / media["filename"]
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError("frozen portrait must be a regular file")
    with path.open("rb") as handle:
        data = handle.read(MAX_ASSET_BYTES + 1)
    if (len(data) > MAX_ASSET_BYTES or len(data) != media["byte_count"]
            or hashlib.sha256(data).hexdigest() != media["sha256"]):
        raise ValueError("frozen portrait bytes do not match manifest")
    if validate_portrait_image(data, media["mime"]) != (media["width"], media["height"]):
        raise ValueError("frozen portrait dimensions do not match manifest")
    return data


def prepare_portrait_post_preview(entry, selected_quote, resolver, asset_dir, *,
                                 destination="normal-philosopher-channel-preview",
                                 download=download_portrait):
    """Prepare a preview. All fallbacks happen before any publication attempt."""
    prepared = prepare_philosopher_message(entry, selected_quote)
    message = prepared.message_text
    qid = entry.get("wikidata", {}).get("qid")
    payload = {
        "version": 1, "mode": "text", "destination": destination, "parse_mode": "HTML",
        "title": prepared.title, "qid": qid, "quote_fingerprint": prepared.quote_fingerprint,
        "message_html": message, "caption_html": None, "media": None,
        "attribution_html": None, "portrait": None,
    }
    preview = {
        "heading_html": message.split("\n", 1)[0], "portrait": None,
        "proposed_caption_html": None, "caption_length_utf16": None,
        "fallback_reason": None, "payload": payload,
    }

    def freeze():
        payload["content_fingerprint"] = _content_fingerprint(payload)
        payload["fingerprint"] = _fingerprint(payload)
        verify_preview_payload(payload, asset_dir)

    reason = "missing QID"
    if qid:
        portrait = resolver.resolve(qid)
        preview["portrait"] = deepcopy(portrait)
        reason = portrait["status"] + ": " + portrait["reason"]
        if portrait["status"] == "available":
            errors = validate_portrait(portrait, qid)
            reason = "invalid portrait metadata: " + "; ".join(errors)
            if not errors:
                credit = portrait_credit(portrait["selected"])
                caption = message + "\n\n" + credit
                preview["proposed_caption_html"] = caption
                try:
                    length = caption_length(caption)
                except ValueError:
                    reason = "caption HTML is not supported"
                else:
                    preview["caption_length_utf16"] = length
                    reason = "complete caption exceeds Telegram's limit"
                    if length <= TELEGRAM_CAPTION_MAX_LENGTH:
                        try:
                            asset = download(portrait, asset_dir)
                            media = {key: asset[key] for key in
                                     ("sha256", "mime", "byte_count", "width", "height")}
                            media.update(filename=Path(asset["path"]).name, kind="portrait", position=1)
                            payload.update(mode="photo", message_html=None, caption_html=caption,
                                           media=media, attribution_html=credit, portrait=deepcopy(portrait))
                            freeze()
                        except (OSError, ValueError, SyntaxError, KeyError, TypeError,
                                requests.RequestException, Image.DecompressionBombError,
                                Image.DecompressionBombWarning) as exc:
                            reason = "portrait download or validation failed: " + str(exc)
                            payload.update(mode="text", message_html=message, caption_html=None,
                                           media=None, attribution_html=None, portrait=None)
                        else:
                            return preview
    preview["fallback_reason"] = reason
    freeze()
    return preview
