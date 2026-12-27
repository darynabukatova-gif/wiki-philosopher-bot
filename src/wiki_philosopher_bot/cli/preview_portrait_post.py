"""Preview a philosopher post in a temporary directory, without posting state."""

import argparse
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from wiki_philosopher_bot.cache import database_file_sha256, load_database
from wiki_philosopher_bot.portrait_post_preview import prepare_portrait_post_preview
from wiki_philosopher_bot.portraits import PortraitResolver, download_portrait
from wiki_philosopher_bot.presentation import select_quote_for_post
from wiki_philosopher_bot.utils import RateLimiter, is_posting_candidate


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", type=Path, required=True)
    parser.add_argument("--title", required=True, help="exact canonical title")
    args = parser.parse_args(argv)
    folder = str(args.data_folder.resolve())
    before = database_file_sha256("database.jsonl", folder)
    entry = load_database("database.jsonl", folder).get(args.title)
    if entry is None or entry["evaluation"]["status"] != "accepted":
        parser.error("title must identify an accepted philosopher")

    limiter = RateLimiter(1)
    asset_dir = Path(tempfile.mkdtemp(prefix="portrait-post-preview-", dir="/tmp"))
    quote = select_quote_for_post(entry, None, None, None, None, None,
                                  chooser=lambda items, **kwargs: items[:1])
    # The shared HTTP helper may print retry diagnostics.
    with redirect_stdout(sys.stderr):
        preview = prepare_portrait_post_preview(
            entry, quote, PortraitResolver(limiter=limiter), asset_dir,
            download=lambda metadata, folder: download_portrait(metadata, folder, limiter=limiter),
        )
    after = database_file_sha256("database.jsonl", folder)
    if before != after:
        raise RuntimeError("database changed during preview")
    preview.update(asset_directory=str(asset_dir), production_posting_candidate=is_posting_candidate(entry),
                   database_sha256_before=before, database_sha256_after=after)
    print(json.dumps(preview, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
