import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from holdout import sandbox, worker
from holdout.client import Client
from holdout.grade import Grade
from holdout.tasks import digest, suite

ROOT = Path(__file__).parent.parent
SUITE = ROOT / "suites" / "starter"
SLOW = "import sys, time\ntime.sleep(3)\n"


def start(*args, env):
    return subprocess.Popen(
        [sys.executable, "-m", "holdout", *args], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        env={**os.environ, "PYTHONUNBUFFERED": "1", **env},
    )


@pytest.fixture
def server(tmp_path):
    proc = start("serve", "--port", "0", "--lease", "3", "--db", str(tmp_path / "e.db"), env={"HOLDOUT_TOKEN": "secret"})
    url = re.search(r"http://\S+", proc.stdout.readline())[0]
    yield {"HOLDOUT_URL": url, "HOLDOUT_TOKEN": "secret"}
    proc.kill()


def wait(check, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := check():
            return found
        time.sleep(0.05)
    raise AssertionError("timed out")


def queue(client, code):
    return client.post("/runs", {
        "name": "t", "suite": digest(SUITE), "tasks": ["merge-slots"], "attempts": 1,
        "solver": {"kind": "given"}, "answers": {"merge-slots": [[{"solution.py": code}]]}})["id"]


def test_killing_a_worker_loses_no_work(server):
    client = Client(server["HOLDOUT_URL"], "secret")
    run = queue(client, SLOW)
    first = start("worker", str(SUITE), "--slots", "1", env=server)
    job = lambda: client.get(f"/runs/{run}")["jobs"][0]
    wait(lambda: job()["state"] == "leased" and client.get(f"/runs/{run}/logs"))
    dead = job()["worker"]
    first.send_signal(signal.SIGKILL)

    second = start("worker", str(SUITE), "--slots", "1", "--once", env=server)
    try:
        wait(lambda: job()["state"] == "leased" and job()["worker"] != dead, 20)
        done = wait(lambda: job()["state"] == "done" and job())
    finally:
        second.kill()
    assert (done["tries"], done["reward"]) == (2, 0)
    text = "".join(line["text"] for line in client.get(f"/runs/{run}/logs"))
    assert text.count("case 1:") == 1


def test_output_arrives_while_the_job_is_running(server):
    client = Client(server["HOLDOUT_URL"], "secret")
    run = queue(client, SLOW)
    proc = start("worker", str(SUITE), "--slots", "1", "--once", env=server)
    try:
        wait(lambda: client.get(f"/runs/{run}/logs"))
        assert client.get(f"/runs/{run}")["jobs"][0]["state"] == "leased"
        proc.wait(60)
    finally:
        proc.kill()


def test_a_worker_survives_a_server_restart(tmp_path):
    env, port = {"HOLDOUT_TOKEN": "secret"}, "8719"
    args = ("serve", "--port", port, "--lease", "10", "--db", str(tmp_path / "r.db"))
    first = start(*args, env=env)
    first.stdout.readline()
    env["HOLDOUT_URL"] = f"http://127.0.0.1:{port}"
    client = Client(env["HOLDOUT_URL"], "secret")
    run = queue(client, SLOW)
    w = start("worker", str(SUITE), "--slots", "1", env=env)
    second = None
    try:
        wait(lambda: client.get(f"/runs/{run}/logs"))
        first.kill()
        first.wait()
        second = start(*args, env=env)
        second.stdout.readline()
        done = wait(lambda: (j := client.get(f"/runs/{run}")["jobs"][0])["state"] == "done" and j)
        assert done["tries"] == 1
    finally:
        for proc in (first, second, w):
            proc and proc.kill()


def test_a_sandbox_that_keeps_dying_scores_zero(server, monkeypatch):
    """A submission that brings the sandbox down gets three tries, then the blame."""
    def dies(*args, **options):
        raise sandbox.SandboxDied("the container died with exit code 2")

    monkeypatch.setattr(worker, "attempt", dies)
    client, tasks = Client(server["HOLDOUT_URL"], "secret"), suite(SUITE)
    run = queue(client, "")
    for state in ("queued", "queued", "done"):
        worker.work(client, tasks, client.post("/claim", {"worker": "w", "suite": digest(SUITE)}))
        [job] = client.get(f"/runs/{run}")["jobs"]
        assert job["state"] == state
    assert (job["reward"], job["reason"]) == (0, "sandbox died")


@pytest.mark.parametrize("when", ["before", "during"])
def test_a_suite_edited_under_a_worker_is_not_graded(server, tmp_path, monkeypatch, when):
    shutil.copytree(SUITE / "merge-slots", tmp_path / "suite" / "merge-slots")
    held, script = suite(tmp_path / "suite"), tmp_path / "suite" / "merge-slots" / "tests" / "test.sh"
    client = Client(server["HOLDOUT_URL"], "secret")
    queue(client, "")
    if when == "before":
        script.write_text("echo 1 > /logs/verifier/reward.txt")
    started = []

    def attempt(*args, **options):
        started.append(True)
        script.write_text("true")
        return Grade(1, "passed", 1)

    monkeypatch.setattr(worker, "attempt", attempt)
    job = client.post("/claim", {"worker": "w", "suite": digest(SUITE)})
    worker.work(client, held, job)
    [job] = client.get(f"/runs/{job['run']}")["jobs"]
    assert job["reward"] is None and "edited after this worker started" in job["reason"]
    assert started == ([True] if when == "during" else [])
