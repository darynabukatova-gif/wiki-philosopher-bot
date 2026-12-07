"""Manually create a new pending notification from one cancelled event."""
import argparse
import json

from wiki_philosopher_bot.cache import load_database
from wiki_philosopher_bot.config import CANONICAL_DATA_FOLDER, DATABASE_FILE
from wiki_philosopher_bot.recent_death_requeue import requeue_cancelled_recent_death_notification
from wiki_philosopher_bot.runtime import persistence_lock


def main(argv=None):
    parser = argparse.ArgumentParser(description="Requeue one cancelled recent-death notification as a new pending event.")
    parser.add_argument("--data-folder", default=CANONICAL_DATA_FOLDER)
    parser.add_argument("--notification-id", required=True)
    parser.add_argument("--note", required=True)
    args = parser.parse_args(argv)
    database = load_database(DATABASE_FILE, args.data_folder)
    result = requeue_cancelled_recent_death_notification(
        database, args.notification_id, args.note, args.data_folder, persistence_lock,
    )
    print(json.dumps(result.as_report(), ensure_ascii=False, indent=2))
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
