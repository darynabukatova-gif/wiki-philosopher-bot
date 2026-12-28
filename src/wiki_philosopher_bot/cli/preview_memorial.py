"""Read-only experimental memorial eligibility and formatting preview."""

import argparse
import json
import sys
import tempfile
from contextlib import redirect_stdout
from datetime import date, datetime, timezone
from pathlib import Path

from wiki_philosopher_bot.cache import database_file_sha256, load_database
from wiki_philosopher_bot.memorial_preview import (
    DEFAULT_MEMORIAL_FRESHNESS_DAYS, evaluate_memorial_eligibility,
    prepare_memorial_preview,
)
from wiki_philosopher_bot.portraits import PortraitResolver, download_portrait
from wiki_philosopher_bot.utils import RateLimiter


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", type=Path, required=True)
    parser.add_argument("--title", required=True, help="exact canonical title")
    parser.add_argument("--today", type=date.fromisoformat,
                        help="UTC civil date for deterministic policy review (YYYY-MM-DD)")
    parser.add_argument("--freshness-days", type=int, default=DEFAULT_MEMORIAL_FRESHNESS_DAYS)
    parser.add_argument("--no-portrait", action="store_true",
                        help="skip Wikimedia retrieval and preview the complete text mode only")
    args = parser.parse_args(argv)
    folder = str(args.data_folder.resolve())
    before = database_file_sha256("database.jsonl", folder)
    entry = load_database("database.jsonl", folder).get(args.title)
    if entry is None:
        parser.error("title must identify an exact canonical record")
    today = args.today or datetime.now(timezone.utc).date()
    eligibility = evaluate_memorial_eligibility(
        entry, today=today, freshness_days=args.freshness_days,
        existing_publications=entry.get("memorial_publications", []),
    )
    preview = {"eligibility": eligibility}
    if eligibility["eligible"]:
        quotes = entry.get("quotes", {}).get("items", [])
        quote = next((item for item in quotes if isinstance(item, dict)
                      and isinstance(item.get("text"), str) and item["text"]), None)
        asset_dir = Path(tempfile.mkdtemp(prefix="memorial-preview-", dir="/tmp"))
        resolver = PortraitResolver(limiter=RateLimiter(1))
        if args.no_portrait:
            class MissingPortrait:
                def resolve(self, qid):
                    return {"status": "absent", "qid": qid,
                            "reason": "portrait retrieval skipped by --no-portrait"}
            resolver = MissingPortrait()
        with redirect_stdout(sys.stderr):
            prepared = prepare_memorial_preview(
                entry, eligibility, quote, resolver, asset_dir,
                download=lambda portrait, path: download_portrait(
                    portrait, path, limiter=RateLimiter(1)),
            )
        prepared["asset_directory"] = str(asset_dir)
        preview["publication_preview"] = prepared
    after = database_file_sha256("database.jsonl", folder)
    if before != after:
        raise RuntimeError("database changed during read-only memorial preview")
    preview.update(data_folder=folder, database_sha256_before=before,
                   database_sha256_after=after, persistent_memorial_state_created=False,
                   telegram_request_sent=False)
    print(json.dumps(preview, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
