"""Non-publishing diagnostics for the manual public memorial runner."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile

import requests

from ..cache import load_database
from ..memorial_checkpoint import CheckpointError, MemorialCheckout, STORE
from ..memorial_preview import evaluate_memorial_eligibility, memorial_event_id
from ..memorial_publication import inspect
from ..normal_photo_attempt import destination_fingerprint
from ..reviewed_memorial_metadata import BIOGRAPHY, DEATH, QID, SOURCES, TITLE, verify_observation


def _json_get(url, *, headers=None, params=None):
    """GET only. Never return error text or a URL that may contain credentials."""
    try:
        response = requests.get(url, headers=headers, params=params,
                                timeout=12, allow_redirects=False)
        if response.status_code != 200:
            return None, response.status_code
        return response.json(), 200
    except (requests.RequestException, ValueError):
        return None, None


def _repository_checks(add, repository, token, get):
    add("remote_write_permission", "Unverified",
        "No write probe performed. An API permission hint does not prove a checkpoint push will be accepted.")
    if not token:
        add("runner_git_credential", "Failed", "DATA_REPO_TOKEN unavailable")
        return
    headers = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"}
    base = "https://api.github.com/repos/" + repository
    repo, status = get(base, headers=headers)
    if not isinstance(repo, dict) or repo.get("private") is not True:
        add("runner_git_credential", "Failed", "Private repository metadata unavailable",
            http_status=status)
        return
    add("runner_git_credential", "Verified", "Runner credential read private repository metadata")
    identity, status = get("https://api.github.com/user", headers=headers)
    login = identity.get("login") if isinstance(identity, dict) else None
    if isinstance(login, str) and re.fullmatch(r"[A-Za-z0-9-]{1,39}", login):
        add("credential_identity", "Verified", "GitHub authenticated user profile", login=login)
    else:
        add("credential_identity", "Unverified", "User profile unavailable for this credential",
            http_status=status)
    permissions = repo.get("permissions") or {}
    add("git_credential_permission_hint", "Verified" if isinstance(permissions, dict)
        and type(permissions.get("push")) is bool else "Unverified",
        "Repository API push hint for the credential",
        github_push_hint=permissions.get("push") is True if isinstance(permissions, dict)
        and "push" in permissions else None)
    branch, _ = get(base + "/branches/main", headers=headers)
    protection, protection_status = get(base + "/branches/main/protection", headers=headers)
    rules, rules_status = get(base + "/rules/branches/main", headers=headers)
    rulesets, rulesets_status = get(base + "/rulesets?includes_parents=true&per_page=100", headers=headers)
    if isinstance(branch, dict) and type(branch.get("protected")) is bool:
        add("main_protection_flag", "Verified", "GitHub branch flag observed",
            protected=branch["protected"])
    else:
        add("main_protection_flag", "Unverified", "Branch protection flag unavailable")
    add("branch_protection_details",
        "Verified" if isinstance(protection, dict) else "Unverified",
        "Branch protection detail access", http_status=protection_status,
        force_pushes_allowed=(protection.get("allow_force_pushes") or {}).get("enabled")
        if isinstance(protection, dict) else None,
        deletion_allowed=(protection.get("allow_deletions") or {}).get("enabled")
        if isinstance(protection, dict) else None)
    allowed_rule_types = {"creation", "update", "deletion", "non_fast_forward",
                          "pull_request", "required_signatures", "required_status_checks",
                          "required_linear_history", "required_deployments", "workflows"}
    add("main_rulesets", "Verified" if isinstance(rules, list) else "Unverified",
        "Effective main branch rules access", http_status=rules_status,
        recognized_rule_types=sorted({rule["type"] for rule in rules if isinstance(rule, dict)
                                      and rule.get("type") in allowed_rule_types})
        if isinstance(rules, list) else None)
    add("repository_rulesets", "Verified" if isinstance(rulesets, list) else "Unverified",
        "Repository and inherited ruleset listing access", http_status=rulesets_status,
        returned_count=len(rulesets) if isinstance(rulesets, list) else None)
    add("branch_checkpoint_compatibility", "Unverified",
        "Review branch restrictions and credential bypass policy before authorizing a separate write verification.")


def _telegram_checks(add, env, get):
    token = env.get("TELEGRAM_TOKEN", "")
    public, normal, private = (env.get(name, "") for name in (
        "CHANNEL_TELEGRAM_CHAT_ID", "TELEGRAM_CHAT_ID", "RECENT_DEATH_TELEGRAM_CHAT_ID"))
    if not token:
        add("telegram_credentials", "Failed", "TELEGRAM_TOKEN unavailable")
        return
    if not all(re.fullmatch(r"-?[1-9][0-9]*", value) for value in (public, normal, private)):
        add("telegram_destinations", "Failed", "One or more numeric destination secrets are unavailable or invalid")
        return
    base = "https://api.telegram.org/bot" + token

    # Fixed allowlist. No posting transport is imported or used.
    def read(method, **params):
        if method not in ("getMe", "getChat", "getChatMember"):
            raise ValueError("unexpected Telegram method")
        body, status = get(base + "/" + method, params=params)
        if isinstance(body, dict) and body.get("ok") is True and isinstance(body.get("result"), dict):
            return body["result"], status
        return {}, status

    bot, status = read("getMe")
    bot_id = bot.get("id")
    bot_ok = bot.get("is_bot") is True and type(bot_id) is int
    username = bot.get("username")
    if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{2,31}", username):
        username = None
    if username and any(secret and secret in username for secret in (token, public, normal, private)):
        username = None
    add("telegram_bot_identity", "Verified" if bot_ok else "Failed",
        "getMe bot identity verified" if bot_ok else "getMe did not verify a bot",
        http_status=status, username=username if bot_ok else None)
    chats = {}
    for value in dict.fromkeys((public, normal, private)):
        chats[value], _ = read("getChat", chat_id=value)
    channel = chats[public]
    public_ok = (channel.get("type") == "channel" and str(channel.get("id")) == public
                 and bool(channel.get("username")))
    add("public_channel", "Verified" if public_ok else "Failed",
        "Public channel type and configured identity check")
    same = public_ok and normal == public
    add("normal_channel_match", "Verified" if same else "Failed",
        "Normal and memorial destinations must identify the same channel")
    distinct = private != public and chats[private].get("type") == "private" and str(chats[private].get("id")) == private
    add("private_notification_destination", "Verified" if distinct else "Failed",
        "Private notification destination must be a distinct private chat")
    if not public_ok or not bot_ok:
        add("channel_posting_permission", "Unverified", "Verified bot and channel are required")
        return
    member, status = read("getChatMember", chat_id=public, user_id=bot_id)
    user = member.get("user")
    matches_bot = isinstance(user, dict) and user.get("id") == bot_id
    administrator = matches_bot and member.get("status") in ("administrator", "creator")
    can_post = administrator and (member["status"] == "creator" or member.get("can_post_messages") is True)
    add("channel_posting_permission", "Verified" if can_post else "Failed",
        "Bot administrator and channel posting permission check",
        administrator=administrator, can_post_messages=can_post, http_status=status)


def _approved_plantinga(entry, now):
    wd = entry["wikidata"]
    decision = wd.get("reviewed_life_dates", {}).get("death_date") or {}
    observed = decision.get("source_observation") or {}
    summary = entry["summary"]
    if (entry["title"] != TITLE or entry["evaluation"]["status"] != "accepted"
            or summary.get("source") != "reviewed" or summary["text"] != BIOGRAPHY
            or summary.get("review", {}).get("source_urls") != list(SOURCES)
            or wd.get("death_date") != DEATH or decision.get("value") != DEATH
            or decision.get("source_urls") != list(SOURCES)):
        return False
    try:
        evidence, _ = verify_observation({
            "retrieved_at": observed["retrieved_at"],
            "reviewed_at": decision["reviewed_at"],
            "entity": {"id": QID, "title": TITLE, "label": TITLE,
                       "claims": {"P570": [observed["statement"]]}},
        }, now=now)
    except (ValueError, KeyError):
        return False
    return evidence == wd.get("death_time") == decision.get("observed_evidence")


def _data_checks(add, checkout, folder, qid, chat, now):
    canonical = checkout.read_blob("database.jsonl")
    if canonical is None:
        raise CheckpointError("canonical database missing")
    (folder / "database.jsonl").write_bytes(canonical)
    records = load_database("database.jsonl", str(folder))
    add("canonical_snapshot", "Verified", "Schema-validated committed private data",
        sha256=sha256(canonical).hexdigest())
    entries = [e for e in records.values() if e["wikidata"].get("qid") == qid]
    if len(entries) != 1:
        add("memorial_record", "Failed", "QID must resolve to one canonical record")
    else:
        entry = entries[0]
        if qid == QID:
            approved = _approved_plantinga(entry, now)
            wd = entry["wikidata"]
            review = wd.get("reviewed_life_dates", {}).get("death_date") or {}
            add("plantinga_review", "Verified" if approved else "Failed",
                "Approved biography, exact date, institutional review and retained P570 comparison",
                qid=qid, accepted=entry["evaluation"]["status"] == "accepted",
                approved_biography=entry["summary"]["text"] == BIOGRAPHY,
                exact_reviewed_death_date=review.get("value") == DEATH and wd.get("death_date") == DEATH,
                retained_p570=bool(wd.get("death_time")),
                retained_source_observation=bool(review.get("source_observation")),
                death_date=DEATH if approved else None)
        eligibility = evaluate_memorial_eligibility(entry, today=now)
        add("memorial_eligibility", "Verified" if eligibility["eligible"] else "Failed",
            "Current UTC freshness and evidence policy", eligible=eligibility["eligible"],
            age_days=eligibility["age_days"], freshness_days=eligibility["freshness_days"],
            evaluated_date_utc=now.date().isoformat())
    snapshot = checkout.read_blob(STORE)
    if snapshot is None:
        add("production_outbox", "Not applicable", "No committed production memorial store exists")
        return
    if snapshot[18:20] != b"\x01\x01":
        raise CheckpointError("production memorial store depends on WAL or is malformed")
    path = folder / STORE
    path.write_bytes(snapshot)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise CheckpointError("production outbox integrity check failed")
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT event,destination,state FROM memorial").fetchall()
        states = {"pending", "unknown", "sent", "failed", "cancelled"}
        if any(row["state"] not in states for row in rows):
            raise CheckpointError("invalid production outbox state")
        event = memorial_event_id(qid)
        destination = destination_fingerprint(chat) if chat else None
        current = None
        for row in rows:
            if row["event"] == event:
                record = inspect(db, (event, row["destination"]))
                if row["destination"] == destination:
                    current = record["state"]
        unresolved = sum(row["state"] in {"pending", "unknown", "failed"} for row in rows)
    add("production_outbox", "Failed" if unresolved or current is not None else "Verified",
        "Existing event or unresolved rows require inspection before new publication"
        if unresolved or current is not None else "No existing selected event or unresolved rows",
        matching_destination_state=current, unresolved_count=unresolved)


def run_preflight(repository, qid, *, env=None, now=None, get=_json_get, source_folder="."):
    env = os.environ if env is None else env
    now = datetime.now(timezone.utc) if now is None else now
    checks = []

    def add(check, status, detail, **data):
        checks.append(dict(check=check, status=status, detail=detail, **data))

    enabled = env.get("ENABLE_PUBLIC_MEMORIAL_WORKFLOW") == "true"
    add("publication_disabled", "Failed" if enabled else "Verified",
        "Preflight does not set or use the publication opt-in", enabled=enabled)
    try:
        revision = subprocess.check_output(
            ["git", "-C", str(source_folder), "rev-parse", "HEAD"], stderr=subprocess.DEVNULL,
            timeout=10, text=True).strip()
    except (OSError, subprocess.SubprocessError):
        revision = None
    source_ok = revision and re.fullmatch(r"[a-f0-9]{40,64}", revision)
    add("source_checkout", "Verified" if source_ok and revision == env.get("GITHUB_SHA") else "Failed",
        "Source HEAD must match the workflow run revision",
        revision=revision if source_ok else None)
    repo_name = env.get("DATA_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo_name):
        add("private_repository", "Failed", "DATA_REPOSITORY unavailable or invalid")
    else:
        _repository_checks(add, repo_name, env.get("GH_TOKEN"), get)
        try:
            checkout = MemorialCheckout(repository)
            origin = checkout.git("remote", "get-url", "origin").decode()
            expected = "https://github.com/" + repo_name
            if origin.lower() not in (expected.lower(), expected.lower() + ".git"):
                raise CheckpointError("private origin does not match configured repository")
            with tempfile.TemporaryDirectory(prefix="memorial-runner-preflight-") as directory:
                _data_checks(add, checkout, Path(directory), qid,
                             env.get("CHANNEL_TELEGRAM_CHAT_ID", ""), now)
            checkout.verify_remote()
            add("private_checkout", "Verified", "Full checkout matches current private origin/main",
                revision=checkout.revision, branch="main")
        except (CheckpointError, OSError, ValueError, sqlite3.Error, KeyError, TypeError):
            add("private_checkout_or_snapshot", "Failed",
                "Private checkout, committed schema, or outbox validation failed")
    _telegram_checks(add, env, get)
    return dict(mode="read-only preflight", evaluated_at_utc=now.isoformat(),
                passed=not any(check["status"] == "Failed" for check in checks), checks=checks)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True, type=Path)
    parser.add_argument("--qid", required=True)
    args = parser.parse_args(argv)
    if not re.fullmatch(r"Q[1-9][0-9]*", args.qid):
        parser.error("an exact Wikidata QID is required")
    report = run_preflight(args.repository, args.qid)
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
