"""Git-backed snapshots for the independent production memorial outbox."""

from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from uuid import uuid4

from . import memorial_publication as outbox
from .cache import load_database

STORE = "memorial-publication.sqlite"
REF = "refs/heads/main"


class CheckpointError(RuntimeError):
    """The authoritative revision or snapshot could not be verified."""


class MemorialCheckout:
    """Verified private checkout with only read-only Git operations."""

    def __init__(self, repository):
        self.repository = Path(repository).resolve()
        if self.git("rev-parse", "--is-shallow-repository") != b"false":
            raise CheckpointError("memorial checkpoint requires full private repository history")
        if self.git("remote", "get-url", "--all", "origin") != self.git(
                "remote", "get-url", "--push", "--all", "origin"):
            raise CheckpointError("private Git read and write destinations differ")
        self.revision = self.git("rev-parse", "HEAD").decode()
        self.verify_remote()
        self._check_store_history()

    def git(self, *args):
        if args[0] not in {"rev-parse", "remote", "ls-remote", "ls-tree", "log", "show", "cat-file"}:
            raise CheckpointError("unsupported read-only Git operation")
        return self._run_git(*args)

    def _run_git(self, *args, data=None, index=None):
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1")
        if index is not None:
            env["GIT_INDEX_FILE"] = str(index)
        try:
            result = subprocess.run(
                ["git", "-C", str(self.repository), *args], input=data,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=90,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            raise CheckpointError("private Git operation failed: " + args[0]) from None
        # Blob content can end in whitespace or zero bytes. Preserve it exactly.
        return result.stdout if args[0] == "cat-file" else result.stdout.strip()

    def verify_remote(self):
        actual = self.git("ls-remote", "--refs", "origin", REF)
        if actual != (self.revision + "\t" + REF).encode():
            raise CheckpointError("private checkout or checkpoint is stale")

    def _blob(self, revision, path):
        line = self.git("ls-tree", revision, "--", path)
        if not line:
            return None
        fields = line.split()
        if len(fields) != 4 or fields[:2] != [b"100644", b"blob"]:
            raise CheckpointError("unexpected private checkpoint file type")
        return fields[2].decode()

    def _check_store_history(self):
        commits = self.git("log", "--first-parent", "--format=%H", self.revision,
                           "--", STORE).decode().splitlines()
        current = self._blob(self.revision, STORE)
        if commits and (current is None or any(
                self._blob(revision, STORE) == current for revision in commits[1:])):
            raise CheckpointError("production memorial store was removed or reverted")
        if commits and not self.git("show", "-s", "--format=%s", commits[0]).startswith(
                b"Checkpoint public memorial: "):
            raise CheckpointError("production memorial store was changed outside checkpointing")

    def read_blob(self, path):
        blob = self._blob(self.revision, path)
        return self.git("cat-file", "blob", blob) if blob else None


class MemorialCheckpoint(MemorialCheckout):
    def git(self, *args, data=None, index=None):
        return self._run_git(*args, data=data, index=index)

    @contextmanager
    def open(self, *, create=False):
        """Read only committed input from the verified revision."""
        self.verify_remote()
        with tempfile.TemporaryDirectory(prefix="production-memorial-") as directory:
            folder = Path(directory)
            canonical = self._blob(self.revision, "database.jsonl")
            if canonical is None:
                raise CheckpointError("canonical database missing from private revision")
            (folder / "database.jsonl").write_bytes(self.git("cat-file", "blob", canonical))
            entries = load_database("database.jsonl", directory)
            store = self._blob(self.revision, STORE)
            path = folder / STORE
            if store is not None:
                path.write_bytes(self.git("cat-file", "blob", store))
                if path.read_bytes()[18:20] != b"\x01\x01":
                    raise CheckpointError("production SQLite snapshot depends on WAL")
            elif not create:
                raise CheckpointError("production memorial store does not exist")
            with closing(outbox.connect(path, create=create)) as db:
                if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                    raise CheckpointError("production SQLite snapshot must use rollback journal mode")
                yield db, entries

    def save(self, db, state):
        """Commit a self-contained snapshot as a child of the verified remote tip."""
        self.verify_remote()
        with tempfile.TemporaryDirectory(prefix="memorial-checkpoint-") as directory:
            folder = Path(directory)
            path = folder / STORE
            with closing(sqlite3.connect(path)) as snapshot:
                db.backup(snapshot)
                if snapshot.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                    raise CheckpointError("cannot create standalone SQLite checkpoint")
                if snapshot.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise CheckpointError("SQLite memorial checkpoint failed integrity check")
            blob = self.git("hash-object", "-w", "--stdin", data=path.read_bytes()).decode()
            index = folder / "index"
            self.git("read-tree", self.revision, index=index)
            self.git("update-index", "--add", "--cacheinfo", f"100644,{blob},{STORE}", index=index)
            tree = self.git("write-tree", index=index).decode()
            commit = self.git("commit-tree", tree, "-p", self.revision, "-m",
                              f"Checkpoint public memorial: {state} ({uuid4()})").decode()
            # Plain fast-forward push. Another child of the same tip wins or loses atomically.
            self.git("push", "--no-follow-tags", "origin", f"{commit}:{REF}")
            self.revision = commit
            self.verify_remote()
