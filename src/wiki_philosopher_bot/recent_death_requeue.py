"""Explicit manual requeue for one cancelled recent-death notification."""
import copy

from wiki_philosopher_bot.cache import (
    DatabaseBackupResult, create_database_backup, rewrite_database,
)
from wiki_philosopher_bot.config import (
    DATABASE_BACKUP_FOLDER, DATABASE_FILE, OPERATIONAL_BACKUP_RETENTION_DAYS,
)
from wiki_philosopher_bot.database_schema import (
    make_pending_recent_death_notification, recent_death_notifications,
    validate_database_dataset,
)
from wiki_philosopher_bot.recent_death_outbox import (
    RecentDeathOperationResult, format_recent_death_notification,
    locate_recent_death_notification, unresolved_recent_death_notifications,
)


def requeue_cancelled_recent_death_notification(
    database, notification_id, note, data_folder, persistence_lock,
):
    """Create a new pending event from a verified-cancelled source event."""
    result = RecentDeathOperationResult(False, "requeue", notification_id=None, source_notification_id=notification_id)
    if not isinstance(note, str) or not note.strip():
        result.error_kind, result.error_summary = "validation", "requeue requires a note"
        return result
    errors = validate_database_dataset(list(database.values()))
    if errors:
        result.error_kind, result.error_summary = "database_invalid", errors[0]
        return result
    located = locate_recent_death_notification(database, notification_id)
    if located is None:
        result.error_kind, result.error_summary = "not_found", "notification was not found exactly once"
        return result
    title, entry, source = located
    result.title, result.starting_state = title, source.get("state")
    if source.get("state") != "cancelled":
        result.error_kind, result.error_summary = "invalid_state", "only a cancelled notification can be requeued"
        return result
    death_date = source.get("death_date")
    wikidata = entry.get("wikidata", {})
    if (not isinstance(death_date, str) or not death_date
            or source.get("title") != title
            or source.get("qid") != wikidata.get("qid")
            or death_date != wikidata.get("death_date")):
        result.error_kind, result.error_summary = "source_mismatch", "source notification no longer matches canonical death data"
        return result
    unresolved = unresolved_recent_death_notifications(database)
    if unresolved:
        result.error_kind, result.error_summary = "unresolved_blocker", "an unresolved recent-death notification already exists"
        return result
    same_death = [event for event in recent_death_notifications(entry)
                  if event.get("qid") == source.get("qid") and event.get("death_date") == death_date]
    if any(event.get("state") == "sent" for event in same_death):
        result.error_kind, result.error_summary = "already_sent", "a sent notification already exists for this death"
        return result
    if any(event is not source and event.get("state") == "pending" for event in same_death):
        result.error_kind, result.error_summary = "duplicate_pending", "a pending notification already exists for this death"
        return result
    message = format_recent_death_notification(entry, death_date)
    new_event = make_pending_recent_death_notification(title, source["qid"], death_date, message)
    candidate = copy.deepcopy(database)
    candidate[title].setdefault("recent_death_notifications", []).append(new_event)
    errors = validate_database_dataset(list(candidate.values()))
    if errors:
        result.error_kind, result.error_summary = "validation", errors[0]
        return result
    backup = create_database_backup(
        data_folder, DATABASE_BACKUP_FOLDER, "before-requeue-recent-death",
        OPERATIONAL_BACKUP_RETENTION_DAYS, preserve=False, kind="operational",
        persistence_lock=persistence_lock, filename=DATABASE_FILE,
    )
    if not backup.created:
        result.error_kind, result.error_summary = "backup_failure", backup.error_reason
        return result
    try:
        rewrite_database(candidate, DATABASE_FILE, data_folder, persistence_lock)
    except OSError:
        result.error_kind, result.error_summary = "persistence_error", "new pending notification could not be persisted"
        return result
    database.clear(); database.update(candidate)
    result.ok, result.notification_id, result.ending_state = True, new_event["notification_id"], "pending"
    result.persistence_succeeded = True
    return result
