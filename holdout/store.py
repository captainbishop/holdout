"""Runs, jobs, logs and worker tokens, in SQLite or Postgres.

A worker holds a job on a short lease and must keep renewing it. If the worker dies,
the lease runs out and another worker takes the job. Each claim issues a new token,
and every write needs the current one, so a worker that comes back late can't
overwrite the result of the worker that replaced it.

With Postgres, several servers can share one queue.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, suite TEXT NOT NULL,
    solver TEXT NOT NULL, attempts INTEGER NOT NULL, created DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id {serial}, run TEXT NOT NULL REFERENCES runs(id),
    task TEXT NOT NULL, attempt INTEGER NOT NULL, answers TEXT,
    state TEXT NOT NULL DEFAULT 'queued', tries INTEGER NOT NULL DEFAULT 0,
    worker TEXT, token TEXT, lease_until DOUBLE PRECISION,
    reward DOUBLE PRECISION, reason TEXT, seconds DOUBLE PRECISION, finished DOUBLE PRECISION,
    tokens_in BIGINT, tokens_out BIGINT,
    UNIQUE (run, task, attempt)
);
CREATE INDEX IF NOT EXISTS jobs_open ON jobs(id) WHERE state IN ('queued', 'leased');
CREATE TABLE IF NOT EXISTS logs (
    seq {serial}, job BIGINT NOT NULL REFERENCES jobs(id), at DOUBLE PRECISION NOT NULL, text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS logs_job ON logs(job, seq);
CREATE TABLE IF NOT EXISTS workers (
    name TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE, created DOUBLE PRECISION NOT NULL
);
"""


def _upgrade(execute: Callable) -> None:
    """Add the columns an older database doesn't have. ALTER TABLE waits for every other server, so look first."""
    if "tokens_out" not in [column[0] for column in execute("SELECT * FROM jobs LIMIT 0").description]:
        for name in ("tokens_in", "tokens_out"):
            execute(f"ALTER TABLE jobs ADD COLUMN {name} BIGINT")


class Sqlite:
    # AUTOINCREMENT never reuses a number. A reader asks for the lines after the last one it
    # saw, so it would miss a line that reused an old number.
    serial, skip_locked, lock_run = "INTEGER PRIMARY KEY AUTOINCREMENT", "", ""

    def __init__(self, path: str):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.executescript("PRAGMA journal_mode = WAL; PRAGMA busy_timeout = 5000; PRAGMA foreign_keys = ON;")
        self._db.executescript(SCHEMA.format(serial=self.serial))
        _upgrade(self._db.execute)

    @contextmanager
    def transaction(self) -> Iterator[Callable]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db.execute
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def now(self) -> float:
        return time.time()

    def close(self) -> None:
        self._db.close()


class Postgres:
    serial = "BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY"
    skip_locked = "FOR UPDATE OF jobs SKIP LOCKED"
    # Readers ask for logs after the last number they saw. Without this lock, two workers
    # could save lines out of order, and a reader would miss the lower number. Output can
    # reach the disk a moment later, so the next worker doesn't wait for that.
    lock_run = (
        "SELECT set_config('synchronous_commit', 'off', true) FROM runs "
        "WHERE id = (SELECT run FROM jobs WHERE id = ?) FOR NO KEY UPDATE"
    )

    def __init__(self, url: str):
        try:
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool
        except ImportError:
            raise SystemExit("Postgres needs one more package: pip install 'psycopg[binary,pool]'") from None
        self._pool = ConnectionPool(url, min_size=1, max_size=20, kwargs={"row_factory": dict_row}, open=True)
        self._offset, self._checked = 0.0, float("-inf")
        with self._pool.connection() as db:
            # Two servers starting together would otherwise race to create the tables.
            db.execute("SELECT pg_advisory_xact_lock(4841)")
            db.execute(SCHEMA.format(serial=self.serial))
            _upgrade(db.execute)

    @contextmanager
    def transaction(self) -> Iterator[Callable]:
        with self._pool.connection() as db:
            yield lambda sql, args=(): db.execute(sql.replace("?", "%s"), args)

    def now(self) -> float:
        """Follow the database's clock, so servers whose own clocks differ agree on the time."""
        if time.monotonic() - self._checked > 10:
            with self._pool.connection() as db:
                now = db.execute("SELECT EXTRACT(EPOCH FROM clock_timestamp())::float8 AS now").fetchone()["now"]
            self._offset, self._checked = now - time.monotonic(), time.monotonic()
        return time.monotonic() + self._offset

    def close(self) -> None:
        self._pool.close()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, where: str, *, lease: float = 15, max_tries: int = 3, clock: Callable[[], float] | None = None):
        self.db = Postgres(where) if where.startswith(("postgres://", "postgresql://")) else Sqlite(where)
        self.lease, self.max_tries, self.clock = lease, max_tries, clock or self.db.now
        self.close = self.db.close

    def _read(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.db.transaction() as execute:
            return [dict(row) for row in execute(sql, args).fetchall()]

    def _change(self, sql: str, args: tuple) -> bool:
        with self.db.transaction() as execute:
            return execute(sql, args).rowcount > 0

    def create(
        self, name: str, suite: str, tasks: list[str], attempts: int, solver: dict,
        answers: dict[str, list] | None = None, run: str | None = None,
    ) -> str:
        """Queue one job for each attempt at each task. Asking twice with the same `run` changes nothing."""
        run, given, now = run or secrets.token_hex(8), answers or {}, self.clock()
        with self.db.transaction() as execute:
            new = execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (run, name, suite, json.dumps(solver), attempts, now)).rowcount
            rows = [
                (run, task, attempt, json.dumps(given[task][attempt % len(given[task])]) if task in given else None)
                for attempt in range(attempts) for task in tasks] if new else []
            for n in range(0, len(rows), 500):
                part = rows[n:n + 500]
                execute(
                    f"INSERT INTO jobs (run, task, attempt, answers) VALUES {', '.join(['(?, ?, ?, ?)'] * len(part))}",
                    tuple(value for row in part for value in row))
        return run

    def cancel(self, run: str) -> bool:
        """Drop the jobs that haven't finished. Workers notice when they next renew, and stop."""
        return self._change(
            "UPDATE jobs SET state = 'error', reason = 'cancelled', finished = ? WHERE run = ? AND state IN ('queued', 'leased')",
            (self.clock(), run))

    def claim(self, worker: str, suite: str) -> dict | None:
        now, token = self.clock(), secrets.token_hex(16)
        with self.db.transaction() as execute:
            execute(
                "UPDATE jobs SET state = 'error', reason = 'lost by ' || tries || ' workers', finished = ? "
                "WHERE state = 'leased' AND lease_until < ? AND tries >= ?", (now, now, self.max_tries))
            row = execute(
                "SELECT jobs.id FROM jobs JOIN runs ON runs.id = jobs.run WHERE runs.suite = ? "
                "AND (state = 'queued' OR (state = 'leased' AND lease_until < ?)) "
                f"ORDER BY jobs.id LIMIT 1 {self.db.skip_locked}", (suite, now)).fetchone()
            if row is None:
                return None
            execute(
                "UPDATE jobs SET state = 'leased', tries = tries + 1, worker = ?, token = ?, lease_until = ? WHERE id = ?",
                (worker, token, now + self.lease, row["id"]))
            execute("DELETE FROM logs WHERE job = ?", (row["id"],))
            job = dict(execute(
                "SELECT jobs.id, run, task, attempt, answers, token, tries, solver FROM jobs JOIN runs ON runs.id = jobs.run "
                "WHERE jobs.id = ?", (row["id"],)).fetchone())
        job["solver"], job["answers"] = json.loads(job["solver"]), json.loads(job["answers"] or "null")
        return job | {"lease": self.lease, "last_try": job["tries"] >= self.max_tries}

    def pending(self, suite: str) -> int:
        """Count unfinished jobs, including any that a worker holds and could still lose."""
        return self._read(
            "SELECT COUNT(*) AS n FROM jobs JOIN runs ON runs.id = jobs.run WHERE suite = ? AND state IN ('queued', 'leased')", (suite,))[0]["n"]

    def renew(self, job: int, token: str, text: str = "") -> bool:
        """Extend the lease and append log text. False means the job now belongs to someone else."""
        now = self.clock()
        with self.db.transaction() as execute:
            if text and self.db.lock_run:
                execute(self.db.lock_run, (job,))
            held = execute(
                "UPDATE jobs SET lease_until = ? WHERE id = ? AND token = ? AND state = 'leased'",
                (now + self.lease, job, token)).rowcount
            if held and text:
                # Postgres can't store a zero byte in text.
                execute("INSERT INTO logs (job, at, text) VALUES (?, ?, ?)", (job, now, text.replace("\0", "\ufffd")))
            return bool(held)

    def finish(
        self, job: int, token: str, reward: float, reason: str, seconds: float, answers: list, tokens: list[int] | None = None,
    ) -> bool:
        return self._change(
            "UPDATE jobs SET state = 'done', reward = ?, reason = ?, seconds = ?, answers = ?, finished = ?, tokens_in = ?, tokens_out = ? "
            "WHERE id = ? AND token = ? AND state = 'leased'",
            (reward, reason, seconds, json.dumps(answers), self.clock(), *(tokens or (None, None)), job, token))

    def fail(self, job: int, token: str, reason: str) -> bool:
        """Report an infrastructure fault. The job goes back in the queue until its tries run out."""
        return self._change(
            "UPDATE jobs SET state = CASE WHEN tries < ? THEN 'queued' ELSE 'error' END, reason = ?, finished = ? "
            "WHERE id = ? AND token = ? AND state = 'leased'",
            (self.max_tries, reason[:500].replace("\0", "\ufffd"), self.clock(), job, token))

    def run(self, run: str) -> dict | None:
        found = self._read("SELECT * FROM runs WHERE id = ?", (run,))
        if not found:
            return None
        jobs = self._read(
            "SELECT id, task, attempt, state, tries, worker, reward, reason, seconds, finished, tokens_in, tokens_out "
            "FROM jobs WHERE run = ? ORDER BY task, attempt", (run,))
        return {**found[0], "solver": json.loads(found[0]["solver"]), "jobs": jobs}

    def runs(self) -> list[dict]:
        return self._read(
            "SELECT runs.id, name, created, COUNT(*) AS jobs, COUNT(*) FILTER (WHERE state = 'done') AS done, "
            "COUNT(*) FILTER (WHERE state = 'error') AS errors, COUNT(*) FILTER (WHERE reward = 1) AS passed "
            "FROM runs JOIN jobs ON jobs.run = runs.id GROUP BY runs.id ORDER BY created DESC")

    def logs(self, run: str, after: int = 0) -> list[dict]:
        return self._read(
            "SELECT seq, task, attempt, at, text FROM logs JOIN jobs ON jobs.id = logs.job WHERE run = ? AND seq > ? ORDER BY seq LIMIT 1000", (run, after))

    def answers(self, run: str, task: str, attempt: int) -> list | None:
        found = self._read("SELECT answers FROM jobs WHERE run = ? AND task = ? AND attempt = ?", (run, task, attempt))
        return json.loads(found[0]["answers"] or "null") if found else None

    def add_worker(self, name: str) -> str:
        """Create a token for a worker. Only its hash is kept, so this is the one time it's visible."""
        token = secrets.token_urlsafe(32)
        if not self._change("INSERT INTO workers VALUES (?, ?, ?) ON CONFLICT DO NOTHING", (name, _hash(token), self.clock())):
            raise ValueError(f"there is already a worker called {name}")
        return token

    def remove_worker(self, name: str) -> bool:
        return self._change("DELETE FROM workers WHERE name = ?", (name,))

    def workers(self) -> list[dict]:
        return self._read("SELECT name, created FROM workers ORDER BY name")

    def knows(self, token: str) -> bool:
        return bool(self._read("SELECT 1 AS found FROM workers WHERE token = ?", (_hash(token),)))
