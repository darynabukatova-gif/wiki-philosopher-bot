from datetime import timedelta
import subprocess

import pytest

from test_memorial_preview import record, Resolver, portrait, image_download
from test_memorial_publication import NOW, SUCCESS
from wiki_philosopher_bot import memorial_publication as outbox
from wiki_philosopher_bot.cli import production_memorial as cli
from wiki_philosopher_bot.database_schema import make_empty_database_entry, serialize_database_entries
from wiki_philosopher_bot.memorial_checkpoint import CheckpointError, MemorialCheckpoint, STORE
from wiki_philosopher_bot.telegram_bot import TelegramResult

CHAT = "-1001234"
QID = "Q12345"


def git(folder, *args):
    return subprocess.check_output(["git", "-C", str(folder), *args],
                                   stderr=subprocess.PIPE).strip()


@pytest.fixture
def runner(tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "--bare", str(remote))
    git(remote, "symbolic-ref", "HEAD", "refs/heads/main")
    seed = tmp_path / "seed"
    git(tmp_path, "clone", str(remote), str(seed))
    entry = make_empty_database_entry("Ada Example")
    fixture = record()
    for field in ("evaluation", "wikidata", "summary"):
        entry[field].update(fixture[field])
    wd = entry["wikidata"]
    wd["death_time"].update(rank="normal", year=2026)
    wd["reviewed_life_dates"]["death_date"]["observed_evidence"] = wd["death_time"].copy()
    (seed / "database.jsonl").write_bytes(serialize_database_entries([entry]))
    git(seed, "add", "database.jsonl")
    git(seed, "-c", "user.name=Test", "-c", "user.email=test@example.org",
        "commit", "-m", "Fixture")
    git(seed, "push", "origin", "HEAD:refs/heads/main")
    paths = []

    def clone():
        path = tmp_path / f"runner-{len(paths)}"
        git(tmp_path, "clone", str(remote), str(path))
        git(path, "config", "user.name", "Test")
        git(path, "config", "user.email", "test@example.org")
        paths.append(path)
        return path

    return clone


def prepare(checkpoint, photo=False):
    with checkpoint.open(create=True) as (db, entries):
        entry = entries["Ada Example"]
        _, binding, _ = outbox.review(entry, CHAT, NOW)
        metadata = portrait() if photo else {"status": "absent"}
        key = outbox.prepare(db, entry, CHAT, outbox.review_authorization(binding, NOW),
                             Resolver(metadata), now=NOW, reviewed_at=NOW, download=image_download)
        checkpoint.save(db, "pending")
        return key, outbox._json_fingerprint(outbox.inspect(db, key)["manifest"])


def read(runner, key):
    checkpoint = MemorialCheckpoint(runner())
    with checkpoint.open() as (db, _):
        return outbox.inspect(db, key)


def dispatch(checkpoint, key, confirmation, sender, photo=False, **options):
    with checkpoint.open() as (db, entries):
        transport = {"photo_sender" if photo else "text_sender": sender}
        return cli.dispatch_public(
            checkpoint, db, key, entries["Ada Example"], options.get("chat", CHAT),
            "fixture-token", confirm=confirmation, clock=options.get("clock", lambda: NOW),
            channel_check=options.get("channel_check", lambda *_: None), **transport,
        )


@pytest.mark.parametrize("photo", [True, False])
def test_fresh_runner_checkpoints_and_delivers_once(runner, photo):
    original = runner()
    canonical = (original / "database.jsonl").read_bytes()
    key, confirm = prepare(MemorialCheckpoint(original), photo)
    fresh = runner()
    assert (fresh / "database.jsonl").read_bytes() == canonical
    calls = []

    def sender(*args):
        assert read(runner, key)["state"] == "unknown"
        calls.append(args)
        return SUCCESS

    assert dispatch(MemorialCheckpoint(fresh), key, confirm, sender, photo) == "sent"
    final = read(runner, key)
    assert final["history"][-1]["message_id"] == 35
    if photo:
        assert calls[0][2] == final["manifest"]["payload"]["caption_html"]
    with pytest.raises(ValueError):
        dispatch(MemorialCheckpoint(runner()), key, confirm, sender, photo)
    assert len(calls) == 1
    assert (runner() / "database.jsonl").read_bytes() == canonical


@pytest.mark.parametrize("failure,remote_state", [
    ("before-claim", "pending"), ("post-checkpoint", "unknown"), ("after-send", "unknown"),
])
def test_checkpoint_and_interruption_fail_closed(runner, monkeypatch, failure, remote_state):
    key, confirm = prepare(MemorialCheckpoint(runner()))
    checkpoint = MemorialCheckpoint(runner())
    save = checkpoint.save
    calls = []

    def saving(db, state):
        if (failure, state) in (("before-claim", "unknown"), ("after-send", "sent")):
            raise CheckpointError("fixture persistence failure")
        save(db, state)

    def verify(*_):
        if failure == "post-checkpoint":
            raise CheckpointError("fixture interruption")

    def send(*_):
        calls.append(True)
        return SUCCESS

    monkeypatch.setattr(checkpoint, "save", saving)
    with pytest.raises(CheckpointError):
        dispatch(checkpoint, key, confirm, send, channel_check=verify)
    assert read(runner, key)["state"] == remote_state
    if remote_state == "unknown":
        with pytest.raises(ValueError):
            dispatch(MemorialCheckpoint(runner()), key, confirm, send)
    assert len(calls) == (1 if failure == "after-send" else 0)


def test_concurrent_push_conflict_cannot_send_twice(runner, monkeypatch):
    key, confirm = prepare(MemorialCheckpoint(runner()))
    a = MemorialCheckpoint(runner())
    b = MemorialCheckpoint(runner())
    git_b = b.git
    calls = []

    def sender(*_):
        calls.append(True)
        return SUCCESS

    def race(*args, **kwargs):
        if args[0] == "push":
            assert dispatch(a, key, confirm, sender) == "sent"
        return git_b(*args, **kwargs)

    monkeypatch.setattr(b, "git", race)
    with pytest.raises(CheckpointError, match="push"):
        dispatch(b, key, confirm, sender)
    assert len(calls) == 1
    with pytest.raises(CheckpointError, match="stale"):
        MemorialCheckpoint(b.repository)


@pytest.mark.parametrize("ambiguous", [True, False])
def test_response_reconciliation(runner, ambiguous):
    key, confirm = prepare(MemorialCheckpoint(runner()))
    response = TelegramResult(False, None, None, "ambiguous" if ambiguous else "definite_rejection")
    state = "unknown" if ambiguous else "failed"
    assert dispatch(MemorialCheckpoint(runner()), key, confirm, lambda *_: response) == state
    checkpoint = MemorialCheckpoint(runner())
    with checkpoint.open() as (db, _):
        if ambiguous:
            with pytest.raises(ValueError):
                outbox.reconcile(db, key, "retry", "fixture", NOW)
            outbox.reconcile(db, key, "mark-sent", "fixture", NOW, 36)
            checkpoint.save(db, "sent")
        else:
            outbox.reconcile(db, key, "retry", "fixture", NOW)
            checkpoint.save(db, "pending")
    final = read(runner, key)
    assert final["state"] == ("sent" if ambiguous else "pending")
    assert outbox._json_fingerprint(final["manifest"]) == confirm


@pytest.mark.parametrize("case", ["expired", "destination", "corrupt", "missing"])
def test_invalid_public_dispatch_never_sends(runner, case):
    key, confirm = prepare(MemorialCheckpoint(runner()), photo=True)
    checkpoint = MemorialCheckpoint(runner())
    options = {}
    if case == "expired":
        options["clock"] = lambda: NOW + timedelta(hours=24)
    elif case == "destination":
        options["chat"] = "-1009876"
    else:
        with checkpoint.open() as (db, _):
            with db:
                db.execute("UPDATE memorial SET image=?", (None if case == "missing" else b"bad",))
            checkpoint.save(db, "fixture corruption")
        checkpoint = MemorialCheckpoint(runner())
    with pytest.raises(ValueError):
        dispatch(checkpoint, key, confirm, lambda *_: pytest.fail("unexpected send"),
                 photo=True, **options)


def test_duplicate_and_obsolete_snapshot_rejected(runner):
    first = MemorialCheckpoint(runner())
    key, confirm = prepare(first)
    with pytest.raises(ValueError, match="already exists"):
        prepare(MemorialCheckpoint(runner()))
    assert dispatch(MemorialCheckpoint(runner()), key, confirm, lambda *_: SUCCESS) == "sent"
    restored = runner()
    git(restored, "checkout", first.revision, "--", STORE)
    git(restored, "commit", "-m", "Accidental stale restore")
    git(restored, "push", "origin", "main")
    with pytest.raises(CheckpointError, match="reverted"):
        MemorialCheckpoint(runner())


def test_unconfirmed_pending_checkpoint_cannot_dispatch(runner, monkeypatch):
    checkpoint = MemorialCheckpoint(runner())
    original_git = checkpoint.git

    def fail_push(*args, **kwargs):
        if args[0] == "push":
            raise CheckpointError("fixture rejection")
        return original_git(*args, **kwargs)

    monkeypatch.setattr(checkpoint, "git", fail_push)
    with pytest.raises(CheckpointError, match="rejection"):
        prepare(checkpoint)
    fresh = MemorialCheckpoint(runner())
    with pytest.raises(CheckpointError, match="does not exist"):
        with fresh.open():
            pytest.fail("uncheckpointed attempt became visible")


def test_expiry_during_channel_check_keeps_unknown(runner):
    key, confirm = prepare(MemorialCheckpoint(runner()))
    times = iter((NOW, NOW + timedelta(hours=24)))
    with pytest.raises(CheckpointError, match="authorization changed"):
        dispatch(MemorialCheckpoint(runner()), key, confirm,
                 lambda *_: pytest.fail("unexpected send"), clock=lambda: next(times))
    assert read(runner, key)["state"] == "unknown"


@pytest.mark.parametrize("kind,chat_id,accepted", [
    ("channel", CHAT, True), ("supergroup", CHAT, False),
    ("channel", "-1009876", False),
])
def test_channel_verification(monkeypatch, kind, chat_id, accepted):
    class Response:
        status_code = 200

        def json(self):
            return {"ok": True, "result": {"id": int(chat_id), "type": kind}}

    def post(url, **kwargs):
        assert url.endswith("/getChat") and kwargs["data"] == {"chat_id": CHAT}
        assert kwargs["allow_redirects"] is False
        return Response()

    monkeypatch.setattr(cli.requests, "post", post)
    if accepted:
        cli.verify_channel(CHAT, "fixture-token")
    else:
        with pytest.raises(CheckpointError, match="did not verify"):
            cli.verify_channel(CHAT, "fixture-token")


def test_production_command_defaults_disabled(monkeypatch, capsys):
    monkeypatch.delenv("ENABLE_PUBLIC_MEMORIAL_WORKFLOW", raising=False)
    with pytest.raises(SystemExit) as exc:
        cli.main(["dispatch", "--qid", QID, "--repository", "unused", "--authorize"])
    assert exc.value.code == 2
    assert "disabled" in capsys.readouterr().err
