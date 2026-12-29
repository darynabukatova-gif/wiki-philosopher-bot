"""Review and checkpoint one explicitly authorized public memorial."""

import argparse
from datetime import datetime, timezone
import json
import os
import re
import sqlite3

import requests

from .. import memorial_publication as outbox
from ..memorial_checkpoint import CheckpointError, MemorialCheckpoint
from ..memorial_preview import memorial_event_id
from ..normal_photo_attempt import destination_fingerprint
from ..portraits import PortraitResolver
from ..utils import RateLimiter


def utc_now():
    return datetime.now(timezone.utc)


def verify_channel(chat, token):
    try:
        response = requests.post(
            "https://api.telegram.org/bot" + token + "/getChat",
            data={"chat_id": chat}, timeout=15, allow_redirects=False,
        )
        body = response.json()
        result = body.get("result") if isinstance(body, dict) and body.get("ok") is True else None
        if (response.status_code == 200 and isinstance(result, dict)
                and result.get("type") == "channel" and str(result.get("id")) == chat):
            return
    except (requests.RequestException, ValueError):
        pass
    raise CheckpointError("Telegram did not verify the configured public channel")


def dispatch_public(checkpoint, db, key, entry, chat, token, *, confirm,
                    clock=utc_now, channel_check=verify_channel, **transport):
    def save(state):
        checkpoint.save(db, state)
        if state == "unknown":
            channel_check(chat, token)
            checkpoint.verify_remote()
            # Network delays must not extend authorization or freshness.
            manifest = outbox.inspect(db, key)["manifest"]
            now = clock()
            _, binding, _ = outbox.review(entry, chat, now)
            if binding != manifest["binding"] or not (
                    datetime.fromisoformat(manifest["authorized_at"]) <= now
                    < datetime.fromisoformat(manifest["expires"])):
                raise CheckpointError("review or authorization changed before publication")

    return outbox.dispatch(db, key, entry, chat, token, confirm=confirm,
                           now=clock(), checkpoint=save, **transport)


def run(args):
    chat = os.environ.get("CHANNEL_TELEGRAM_CHAT_ID", "")
    if not re.fullmatch(r"-[1-9][0-9]*", chat):
        raise ValueError("configured numeric channel is required")
    if chat == os.environ.get("RECENT_DEATH_TELEGRAM_CHAT_ID"):
        raise ValueError("channel matches the private notification destination")
    key = memorial_event_id(args.qid), destination_fingerprint(chat)
    checkpoint = MemorialCheckpoint(args.repository)
    now = utc_now()
    with checkpoint.open(create=args.action in ("review", "prepare")) as (db, entries):
        if args.action in ("review", "prepare", "dispatch"):
            matches = [e for e in entries.values() if e["wikidata"].get("qid") == args.qid]
            if len(matches) != 1:
                raise ValueError("QID must resolve to one canonical record")
            entry = matches[0]
        if args.action == "review":
            decision, binding, _ = outbox.review(entry, chat, now)
            return dict(eligibility=decision, binding=binding, reviewed_at=now.isoformat(),
                        authorization=outbox.review_authorization(binding, now))
        if args.action == "prepare":
            reviewed_at = datetime.fromisoformat(args.reviewed_at)
            if reviewed_at.utcoffset() is None:
                raise ValueError("review timestamp requires a timezone")
            outbox.prepare(db, entry, chat, args.confirm, PortraitResolver(RateLimiter(1)),
                           now=now, reviewed_at=reviewed_at)
            outbox.inspect(db, key)
            checkpoint.save(db, "pending")
        record = outbox.inspect(db, key)
        digest = outbox._json_fingerprint(record["manifest"])
        if args.action in ("prepare", "inspect"):
            return dict(state=record["state"], manifest=record["manifest"], confirmation=digest,
                        telegram_message_ids=[h["message_id"] for h in record["history"]
                                              if h["message_id"] is not None])
        if args.confirm != digest:
            raise ValueError("frozen manifest confirmation mismatch")
        if args.action == "dispatch":
            state = dispatch_public(checkpoint, db, key, entry, chat,
                                    os.environ.get("TELEGRAM_TOKEN"), confirm=args.confirm)
            return dict(state=state)
        outbox.reconcile(db, key, args.action, args.note, now, args.message_id)
        state = outbox.inspect(db, key)["state"]
        checkpoint.save(db, state)
        return dict(state=state)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("review", "prepare", "inspect", "dispatch",
                                            "mark-sent", "retry", "cancel"))
    parser.add_argument("--repository", required=True)
    parser.add_argument("--qid", required=True)
    parser.add_argument("--confirm", default="")
    parser.add_argument("--reviewed-at", default="")
    parser.add_argument("--note", default="")
    parser.add_argument("--message-id", type=int)
    parser.add_argument("--authorize", action="store_true")
    args = parser.parse_args(argv)
    if os.environ.get("ENABLE_PUBLIC_MEMORIAL_WORKFLOW") != "true":
        parser.error("public memorial operations are disabled")
    if args.action not in ("review", "inspect") and not args.authorize:
        parser.error("explicit operator authorization is required")
    try:
        result = run(args)
    except CheckpointError as exc:
        parser.exit(1, f"{exc}. Inspect the latest private checkpoint before further action.\n")
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
        parser.exit(1, "Memorial operation refused. Verify the review, destination and latest checkpoint.\n")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return int(args.action == "dispatch" and result["state"] != "sent")


if __name__ == "__main__":
    raise SystemExit(main())
