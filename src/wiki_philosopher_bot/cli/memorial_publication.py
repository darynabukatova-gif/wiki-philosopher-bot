"""Guarded manual memorial publication using a dedicated durable SQLite file."""
import argparse
import json
import os
from contextlib import closing
from datetime import datetime, timezone

from .. import memorial_publication as outbox
from ..cache import database_file_sha256, load_database
from ..memorial_preview import memorial_event_id
from ..portraits import PortraitResolver
from ..utils import RateLimiter


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("review", "prepare", "inspect", "dispatch",
                                            "mark-sent", "retry", "cancel"))
    parser.add_argument("--qid", required=True)
    parser.add_argument("--store")
    parser.add_argument("--data-folder")
    parser.add_argument("--confirm", help="exact review or frozen manifest digest")
    parser.add_argument("--reviewed-at", type=datetime.fromisoformat)
    parser.add_argument("--note", default="")
    parser.add_argument("--message-id", type=int)
    args = parser.parse_args(argv)
    chat = os.environ.get("MEMORIAL_TELEGRAM_CHAT_ID", "")
    now = datetime.now(timezone.utc)
    key = memorial_event_id(args.qid), outbox.destination_fingerprint(chat)
    if args.action in ("review", "prepare", "dispatch"):
        if not args.data_folder:
            parser.error("--data-folder is required")
        digest_before = database_file_sha256("database.jsonl", args.data_folder)
        records = load_database("database.jsonl", args.data_folder)
        if database_file_sha256("database.jsonl", args.data_folder) != digest_before:
            parser.error("database changed during read; use a stable current snapshot")
        entries = [e for e in records.values() if e["wikidata"].get("qid") == args.qid]
        if len(entries) != 1:
            parser.error("QID must resolve to one record")
        entry = entries[0]
        decision, binding, _ = outbox.review(entry, chat, now)
        if args.action == "review":
            print(json.dumps(dict(eligibility=decision, binding=binding, reviewed_at=now.isoformat(),
                                  authorization=outbox.review_authorization(binding, now)), indent=2))
            return
        if args.action == "prepare" and (
                args.reviewed_at is None or args.reviewed_at.utcoffset() is None
                or args.confirm != outbox.review_authorization(binding, args.reviewed_at)):
            parser.error("prepare requires the reviewed authorization digest")
    if not args.store:
        parser.error("--store is required")
    if args.action == "dispatch" and os.environ.get("ENABLE_MANUAL_MEMORIAL_DISPATCH") != "true":
        parser.error("manual dispatch requires ENABLE_MANUAL_MEMORIAL_DISPATCH=true")
    with closing(outbox.connect(args.store, create=args.action == "prepare",
                                readonly=args.action == "inspect")) as db:
        if args.action == "prepare":
            outbox.prepare(db, entry, chat, args.confirm, PortraitResolver(RateLimiter(1)),
                           now=now, reviewed_at=args.reviewed_at)
        record = outbox.inspect(db, key)
        digest = outbox._json_fingerprint(record["manifest"])
        if args.action == "dispatch":
            state = outbox.dispatch(db, key, entry, chat, os.environ.get("TELEGRAM_TOKEN"),
                                    confirm=args.confirm, now=now)
            print(state)
            return 0 if state == "sent" else 1
        elif args.action in ("inspect", "prepare"):
            print(json.dumps(dict(record=record, confirmation=digest), indent=2))
        elif args.confirm == digest:
            outbox.reconcile(db, key, args.action, args.note, now, args.message_id)
        else:
            parser.error("reconciliation requires the inspected manifest digest")


if __name__ == "__main__":
    raise SystemExit(main())
