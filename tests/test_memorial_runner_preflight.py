from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import json

import pytest
import yaml

from wiki_philosopher_bot import memorial_publication as outbox
from wiki_philosopher_bot.cli import memorial_runner_preflight as preflight
from wiki_philosopher_bot.database_schema import make_empty_database_entry, serialize_database_entries
from wiki_philosopher_bot.memorial_checkpoint import MemorialCheckout, MemorialCheckpoint, STORE
from wiki_philosopher_bot import reviewed_memorial_metadata as reviewed

NOW = datetime(2026, 12, 29, tzinfo=timezone.utc)
REV = "a" * 40
PUBLIC = "-1001234567890"
PRIVATE = "1234567890"


@pytest.fixture
def runner(tmp_path, monkeypatch):
    entry = make_empty_database_entry(reviewed.TITLE)
    entry["evaluation"]["status"] = "accepted"
    entry["summary"]["text"] = reviewed.OLD_BIOGRAPHY
    entry["wikidata"].update(status="available", qid=reviewed.QID, birth_year=1932,
                             birth_date="1932-11-15", death_year=2026, death_date=reviewed.DEATH)
    stamp = "2026-12-28T00:00:00+00:00"
    statement = dict(id=reviewed.QID+"$fixture", rank="normal", mainsnak=dict(
        property="P570", snaktype="value", datatype="time", datavalue=dict(type="time",
        value=dict(time="+2026-12-22T00:00:00Z", precision=11,
                   calendarmodel=reviewed.GREGORIAN, before=0, after=0, timezone=0))))
    observation = dict(retrieved_at=stamp, reviewed_at=stamp, entity=dict(
        id=reviewed.QID, title=reviewed.TITLE, label=reviewed.TITLE, claims={"P570": [statement]}))
    _, entry = reviewed.build_proposal({reviewed.TITLE: entry}, observation,
                                       expected_qid=reviewed.QID, now=NOW)
    raw = serialize_database_entries([entry])
    db_path = tmp_path / "database.jsonl"
    db_path.write_bytes(raw)
    env = dict(GITHUB_SHA=REV, DATA_REPOSITORY="fixture/private", GH_TOKEN="runner-secret-token",
               TELEGRAM_TOKEN="secret-telegram-token", CHANNEL_TELEGRAM_CHAT_ID=PUBLIC,
               TELEGRAM_CHAT_ID=PUBLIC, RECENT_DEATH_TELEGRAM_CHAT_ID=PRIVATE)
    commands = []
    requests_seen = []
    settings = dict(channel_type="channel", can_post=True)
    store = tmp_path / STORE

    def safe_git(self, *args):
        commands.append(args[0])
        if args[:2] == ("rev-parse", "--is-shallow-repository"):
            return b"false"
        if args[0] == "remote":
            return b"https://github.com/fixture/private.git"
        if args[0] == "rev-parse":
            return REV.encode()
        if args[0] == "ls-remote":
            return (REV + "\trefs/heads/main").encode()
        if args[0] == "log":
            return b""
        if args[0] == "ls-tree":
            path = args[-1]
            return f"100644 blob {'b' if path == 'database.jsonl' else 'c'}\t{path}".encode() if (
                path == "database.jsonl" or store.exists()) else b""
        if args[0] == "cat-file":
            return db_path.read_bytes() if args[-1] == "b" else store.read_bytes()
        pytest.fail("unexpected Git operation")

    def get(url, *, headers=None, params=None):
        endpoint = url.rsplit("/", 1)[-1]
        requests_seen.append(endpoint)
        if url.startswith("https://api.github.com/"):
            assert headers["Authorization"] == "Bearer " + env["GH_TOKEN"]
            if endpoint == "private":
                return {"private": True, "permissions": {"push": True}}, 200
            if endpoint == "user":
                return {"login": "fixture-user"}, 200
            if endpoint == "protection":
                return None, 403
            return {"protected": False}, 200
        assert endpoint in ("getMe", "getChat", "getChatMember")
        if endpoint == "getMe":
            return {"ok": True, "result": {"id": 123, "is_bot": True}}, 200
        if endpoint == "getChat":
            is_public = params["chat_id"] == PUBLIC
            return {"ok": True, "result": {"id": int(params["chat_id"]), "username": "channel",
                    "type": settings["channel_type"] if is_public else "private"}}, 200
        return {"ok": True, "result": {"user": {"id": 123}, "status": "administrator",
                "can_post_messages": settings["can_post"]}}, 200

    def forbidden(*args, **kwargs):
        pytest.fail("publishing or write path was reached")

    monkeypatch.setattr(MemorialCheckout, "_run_git", safe_git)
    monkeypatch.setattr(MemorialCheckpoint, "save", forbidden)
    monkeypatch.setattr(preflight.subprocess, "check_output", lambda *a, **k: REV)
    # Captured here only so tests can create a synthetic pending outbox before running preflight.
    prepare = outbox.prepare
    monkeypatch.setattr(outbox, "prepare", forbidden)
    monkeypatch.setattr(outbox, "dispatch", forbidden)
    monkeypatch.setattr(preflight.requests, "post", forbidden)
    return dict(entry=entry, env=env, get=get, path=tmp_path, store=store, raw=raw,
                commands=commands, requests=requests_seen, settings=settings, prepare=prepare)


def run(runner, now=NOW):
    report = preflight.run_preflight(runner["path"], reviewed.QID, env=runner["env"],
                                     now=now, get=runner["get"])
    assert (runner["path"] / "database.jsonl").read_bytes() == runner["raw"]
    serialized = json.dumps(report)
    for secret in ("runner-secret-token", "secret-telegram-token", PUBLIC, PRIVATE, "Bearer"):
        assert secret not in serialized
    return report, {c["check"]: c for c in report["checks"]}


def test_disabled_preflight_reads_only(runner):
    report, checks = run(runner)
    assert report["passed"]
    assert checks["publication_disabled"]["status"] == "Verified"
    assert checks["plantinga_review"]["status"] == "Verified"
    assert checks["remote_write_permission"]["status"] == "Unverified"
    assert checks["git_credential_permission_hint"]["github_push_hint"] is True
    assert checks["production_outbox"]["status"] == "Not applicable"
    assert not runner["store"].exists()
    assert set(runner["commands"]) <= {"rev-parse","remote","ls-remote","ls-tree","log","cat-file"}
    assert {"getMe", "getChat", "getChatMember"} <= set(runner["requests"])


@pytest.mark.parametrize("secret", ["GH_TOKEN", "TELEGRAM_TOKEN", "CHANNEL_TELEGRAM_CHAT_ID"])
def test_missing_credentials_or_destination(runner, secret):
    del runner["env"][secret]
    assert not run(runner)[0]["passed"]


def test_wrong_type_and_missing_posting_permission(runner):
    runner["settings"]["channel_type"] = "supergroup"
    assert run(runner)[1]["public_channel"]["status"] == "Failed"
    runner["settings"].update(channel_type="channel",can_post=False)
    assert run(runner)[1]["channel_posting_permission"]["status"] == "Failed"


def test_expired_review_is_ineligible(runner):
    report, checks = run(runner, now=datetime(2027, 1, 23, tzinfo=timezone.utc))
    assert not report["passed"] and checks["memorial_eligibility"]["status"] == "Failed"
    assert checks["plantinga_review"]["status"] == "Verified"


def test_unresolved_outbox_is_read_only(runner):
    class MissingPortrait:
        def resolve(self, qid):
            return {"status": "absent"}
    entry = runner["entry"]
    _, binding, _ = outbox.review(entry, PUBLIC, NOW)
    authorization = outbox.review_authorization(binding, NOW)
    with closing(outbox.connect(runner["store"], create=True)) as db:
        key = runner["prepare"](db, entry, PUBLIC, authorization, MissingPortrait(), now=NOW,
                                reviewed_at=NOW)
        outbox._transition(db, key, ("pending",), "unknown", "fixture interruption", NOW)
    before = runner["store"].read_bytes()
    report, checks = run(runner)
    assert not report["passed"]
    assert checks["production_outbox"]["matching_destination_state"] == "unknown"
    assert runner["store"].read_bytes() == before


def test_workflow_preflight_is_exclusive_and_unscheduled():
    workflow = yaml.load(Path(".github/workflows/manual-memorial.yml").read_text(), Loader=yaml.BaseLoader)
    assert list(workflow["on"]) == ["workflow_dispatch"]
    job = workflow["jobs"]["memorial"]
    assert "inputs.action == 'preflight' ||" in job["if"]
    preflight_step = next(step for step in job["steps"] if step.get("name") == "Run read-only runner preflight")
    production_step = next(step for step in job["steps"] if step.get("name") == "Execute one authorized operation")
    assert preflight_step["if"] == "${{ inputs.action == 'preflight' }}"
    assert "inputs.action != 'preflight' &&" in production_step["if"]


def test_http_read_failures_never_emit_urls_headers_or_response_body(monkeypatch, capsys):
    import requests

    def broken(url, **kwargs):
        assert kwargs["allow_redirects"] is False
        raise requests.RequestException("contains token and authorization header: " + url)

    monkeypatch.setattr(preflight.requests, "get", broken)
    assert preflight._json_get("https://example.test/secret-token",
                               headers={"Authorization":"Bearer secret-token"}) == (None,None)
    assert capsys.readouterr() == ("", "")
