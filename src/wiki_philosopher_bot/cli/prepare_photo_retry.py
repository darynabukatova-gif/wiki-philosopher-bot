"""Prepare one manually authorized photo retry using its original frozen bytes."""

import argparse
import json
from wiki_philosopher_bot.cache import load_database
from wiki_philosopher_bot.config import get_telegram_photo_settings
from wiki_philosopher_bot.posting_outbox import prepare_authorized_photo_retry
from wiki_philosopher_bot.runtime import persistence_lock


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-folder", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--old-attempt-id", required=True)
    args = parser.parse_args(argv)
    _url, chat_id = get_telegram_photo_settings()
    if not chat_id:
        parser.error("normal photo destination is required")
    database = load_database("database.jsonl", args.data_folder)
    try:
        result = prepare_authorized_photo_retry(
            database, args.title, args.old_attempt_id, persistence_lock,
            args.data_folder, "database.jsonl", chat_id,
        )
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result.as_report(), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
