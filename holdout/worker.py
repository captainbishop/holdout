"""Claim jobs, run them and report back. Start as many workers as you like, on any machine."""

from __future__ import annotations

import logging
import os
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path

from . import sandbox, tasks
from .client import ApiError, Client
from .grade import attempt
from .solver import solver

log = logging.getLogger("holdout")
FLUSH = 0.25
SWEEP = 60


class Lease:
    """Renew a job in the background and send its output as it appears."""

    def __init__(self, client: Client, job: dict):
        self.client, self.job = client, job
        self.lost, self._done = threading.Event(), threading.Event()
        self._lock, self._sending, self._pending = threading.Lock(), threading.Lock(), []
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def write(self, text: str) -> None:
        with self._lock:
            self._pending.append(text)

    def _send(self) -> None:
        with self._sending:
            with self._lock:
                text, self._pending = "".join(self._pending), []
            try:
                held = self.client.post(f"/jobs/{self.job['id']}/renew", {"token": self.job["token"], "text": text})
            except (ApiError, OSError):
                with self._lock:
                    self._pending.insert(0, text)
                raise
            if not held:
                self.lost.set()

    def _loop(self) -> None:
        renewed = time.monotonic()
        while not self._done.wait(FLUSH) and not self.lost.is_set():
            now = time.monotonic()
            if not self._pending and now - renewed < self.job["lease"] / 3:
                continue
            try:
                self._send()
                renewed = now
            except (ApiError, OSError):
                # By now the lease has run out and another worker may have the job.
                if now - renewed > self.job["lease"]:
                    self.lost.set()

    def report(self, path: str, body: dict) -> None:
        """Send the result, and keep trying for as long as the job is still this worker's."""
        while not self.lost.is_set():
            try:
                self._send()
                if self.client.post(f"/jobs/{self.job['id']}/{path}", {"token": self.job["token"], **body}):
                    return
                self.lost.set()
            except OSError as err:
                log.warning("%s #%s: server unavailable, still holding the result: %s", self.job["task"], self.job["attempt"], err)
                time.sleep(1)
        log.warning("%s #%s: lease lost, result dropped", self.job["task"], self.job["attempt"])

    def __enter__(self) -> Lease:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._done.set()
        self._thread.join()


def work(client: Client, suite: dict[str, tasks.Task], job: dict) -> None:
    with Lease(client, job) as lease:
        ask = None
        try:
            task = suite[job["task"]]
            task.check_version()
            ask = solver(task, job, lease.lost)
            grade = attempt(task, ask, on_output=lease.write, cancelled=lease.lost)
            task.check_version()
        except sandbox.SandboxDied as err:
            # Once can be bad luck. If it still happens on the last try, blame the submission.
            if job["last_try"]:
                lease.report("finish", {
                    "reward": 0, "reason": "sandbox died", "seconds": 0, "answers": job["answers"], "tokens": getattr(ask, "tokens", None)})
            else:
                lease.report("fail", {"reason": str(err)})
        except Exception as err:
            log.warning("%s #%s: %s", job["task"], job["attempt"], err)
            lease.report("fail", {"reason": f"{type(err).__name__}: {err}"})
        else:
            lease.report("finish", {
                "reward": grade.reward, "reason": grade.reason, "seconds": grade.seconds, "answers": grade.answers,
                "tokens": getattr(ask, "tokens", None)})


def serve(client: Client, root: str, slots: int, *, once: bool = False, untrusted: bool = False) -> None:
    """Run `slots` jobs at a time. With `once`, return when every job is finished."""
    suite, digest = tasks.suite(root), tasks.digest(Path(root).resolve())
    if untrusted:
        suite = tasks.confine(suite, slots)
    name = f"{socket.gethostname()}-{os.getpid()}-{secrets.token_hex(2)}"
    if sandbox.runtime() in (None, "runc"):
        log.warning("Without gVisor, submissions share this machine's kernel.")

    def tidy() -> None:
        while True:
            try:
                sandbox.sweep()
            except (OSError, subprocess.SubprocessError) as err:
                log.warning("cleanup failed: %s", err)
            time.sleep(SWEEP)

    threading.Thread(target=tidy, daemon=True).start()

    def loop() -> None:
        while True:
            try:
                job = client.post("/claim", {"worker": name, "suite": digest})
                if job:
                    work(client, suite, job)
                elif once and not client.get(f"/pending/{digest}"):
                    return
                else:
                    time.sleep(0.5)
            except ApiError as err:
                log.warning("the server refused a request: %s", err)
                time.sleep(5)
            except OSError as err:
                log.warning("server unavailable: %s", err)
                time.sleep(2)

    threads = [threading.Thread(target=loop, daemon=True) for _ in range(slots)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
