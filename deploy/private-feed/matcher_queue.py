"""One bounded, persistent queue for a single private Matcher runner.

Only opaque IDs are stored here. CVs and job descriptions never enter these
rows, nor do error traces or model output. The caller supplies the account key
from verified Google identity (never from a submitted form).
"""
from contextlib import closing, contextmanager
from dataclasses import dataclass
import os
import re
from secrets import token_hex
import sqlite3
from time import time

OPERATIONS = frozenset({"parse", "preview", "approve"})
SAFE_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}\Z")
JOB_ID = re.compile(r"[0-9a-f]{32}\Z")
ACCOUNT_KEY = re.compile(r"https://accounts\.google\.com\|[A-Za-z0-9._-]{1,255}\Z")


@dataclass(frozen=True)
class Claim:
    id: str
    account: str
    operation: str
    ref: str


class QueueFull(RuntimeError):
    pass


class MatchQueue:
    def __init__(self, path, *, clock=time, ttl=1800, limit=8):
        self.path, self.clock, self.ttl, self.limit = os.fspath(path), clock, ttl, limit
        if not 60 <= ttl <= 86400 or not 1 <= limit <= 32:
            raise ValueError("Invalid queue constraints")

    @contextmanager
    def _transaction(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def initialize(self):
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            if os.fstat(fd).st_mode & 0o077:
                raise ValueError("Queue database is not private")
        finally:
            os.close(fd)
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS operations (
                id TEXT PRIMARY KEY, account TEXT NOT NULL, operation TEXT NOT NULL,
                ref TEXT NOT NULL, state TEXT NOT NULL
                    CHECK(state IN ('queued','running','done','failed')),
                created INTEGER NOT NULL, changed INTEGER NOT NULL
            )""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS queue_active_account
                        ON operations(account) WHERE state IN ('queued','running')""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS queue_one_runner
                        ON operations(state) WHERE state = 'running'""")

    def _now(self):
        return int(self.clock())

    def _expire(self, db, now):
        db.execute("DELETE FROM operations WHERE state != 'running' AND changed <= ?",
                   (now - self.ttl,))

    def enqueue(self, account, operation, ref):
        if (not isinstance(account, str) or not ACCOUNT_KEY.fullmatch(account)
                or operation not in OPERATIONS or not isinstance(ref, str) or not SAFE_ID.fullmatch(ref)):
            raise ValueError("Invalid Matcher operation")
        with self._transaction() as db:
            now = self._now()
            self._expire(db, now)
            count, = db.execute("SELECT COUNT(*) FROM operations WHERE state IN ('queued','running')").fetchone()
            if count >= self.limit:
                raise QueueFull("Matcher is busy. Try again shortly.")
            ident = token_hex(16)
            try:
                db.execute("INSERT INTO operations VALUES (?, ?, ?, ?, 'queued', ?, ?)",
                           (ident, account, operation, ref, now, now))
            except sqlite3.IntegrityError:
                raise QueueFull("An operation is already in progress for this account.") from None
            return ident

    def claim_next(self):
        with self._transaction() as db:
            now = self._now()
            self._expire(db, now)
            if db.execute("SELECT 1 FROM operations WHERE state = 'running'").fetchone():
                return None
            row = db.execute("SELECT id, account, operation, ref FROM operations "
                             "WHERE state = 'queued' ORDER BY created, rowid LIMIT 1").fetchone()
            if row is None:
                return None
            db.execute("UPDATE operations SET state='running', changed=? WHERE id=?", (now, row[0]))
            return Claim(*row)

    def finish(self, ident, *, success):
        if not isinstance(ident, str) or not JOB_ID.fullmatch(ident) or type(success) is not bool:
            raise ValueError("Invalid completion")
        with self._transaction() as db:
            result = db.execute("UPDATE operations SET state=?, changed=? WHERE id=? AND state='running'",
                                ("done" if success else "failed", self._now(), ident))
            return result.rowcount == 1

    def status(self, account, ident):
        if (not isinstance(account, str) or not ACCOUNT_KEY.fullmatch(account)
                or not isinstance(ident, str) or not JOB_ID.fullmatch(ident)):
            return None
        with self._transaction() as db:
            self._expire(db, self._now())
            row = db.execute("SELECT state FROM operations WHERE id=? AND account=?",
                             (ident, account)).fetchone()
            return row[0] if row else None

    def fail_interrupted(self):
        """Only call after the supervisor proves no prior inference is running."""
        with self._transaction() as db:
            return db.execute("UPDATE operations SET state='failed', changed=? WHERE state='running'",
                              (self._now(),)).rowcount
