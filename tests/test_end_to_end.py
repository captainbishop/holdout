import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from model_api import serve, stream

from holdout import cli, sandbox, worker
from holdout.client import Client
from holdout.grade import Grade, NoAnswer, attempt, reference
from holdout.tasks import digest, suite

ROOT = Path(__file__).parent.parent
SUITE = ROOT / "suites" / "starter"
POSTGRES = os.environ.get("HOLDOUT_TEST_POSTGRES")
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


@pytest.mark.skipif(not POSTGRES, reason="HOLDOUT_TEST_POSTGRES is not set")
def test_losing_a_server_does_not_stop_a_run(tmp_path):
    """Two servers share a queue in Postgres. One is killed while a job is running."""
    env = {"HOLDOUT_TOKEN": "secret", "HOLDOUT_DB": POSTGRES}
    servers = [start("serve", "--port", "0", env=env) for _ in range(2)]
    urls = [re.search(r"http://\S+", proc.stdout.readline())[0] for proc in servers]
    env["HOLDOUT_URL"] = ",".join(urls)
    client = Client(env["HOLDOUT_URL"], "secret")
    run = queue(client, SLOW)
    w = start("worker", str(SUITE), "--slots", "1", "--once", env=env)
    try:
        wait(lambda: client.get(f"/runs/{run}/logs"))
        servers[0].kill()
        servers[0].wait()
        assert w.wait(60) == 0
        [job] = client.get(f"/runs/{run}")["jobs"]
        assert (job["state"], job["tries"]) == ("done", 1)
        text = "".join(line["text"] for line in client.get(f"/runs/{run}/logs"))
        assert text.count("case 1:") == 1 and "1 of 6 cases passed" in text
    finally:
        for proc in (*servers, w):
            proc.kill()


@pytest.fixture
def workers(server):
    procs = [start("worker", str(SUITE), "--slots", "1", env=server) for _ in range(2)]
    yield
    for proc in procs:
        proc.kill()


def call(server, *args):
    """Run a command to the end and return its exit code and output."""
    proc = start(*args, env=server)
    return proc.communicate(timeout=120)[0], proc.returncode


def test_a_run_can_be_followed_and_looked_up_later(server, workers):
    out, code = call(server, "run", str(SUITE), "--name", "reference")
    assert code == 0, out
    assert "[merge-slots #0] 6 of 6 cases passed" in out
    assert "100% average pass rate over 6 tasks (95% interval 54% to 100%)" in out
    run = re.search(r"Run (\w+)", out)[1]
    assert re.fullmatch(rf"{run}  .*  6/6 passed  reference\n", call(server, "list")[0])
    assert call(server, "show", run)[0].strip() in out
    assert "[merge-slots #0] 6 of 6 cases passed" in call(server, "logs", run)[0]


def test_a_model_is_asked_and_its_answers_are_graded(server):
    """The model here gives the right answer to one task, and the same answer to the rest."""
    code = (SUITE / "merge-slots" / "solution" / "solve.sh").read_text().split("<<'PY'\n")[1].removesuffix("PY\n")
    with serve(lambda: (200, {}, stream(f"```python\n{code}```"))) as (url, requests):
        proc = start("worker", str(SUITE), "--slots", "2", env={**server, "HOLDOUT_MODEL_URL": url, "HOLDOUT_MODEL_KEY": "k"})
        try:
            out, status = call(server, "run", str(SUITE), "--name", "m", "--model", "m", "--max-tokens", "9000")
        finally:
            proc.kill()
    assert status == 0, out
    assert re.search(r"merge-slots +1/1\n", out) and out.count("0/1  failed") == 5
    assert "24 tokens in, 30 out\n" in out
    assert [request["max_tokens"] for request in requests] == [9000] * 6


def test_a_cancelled_run_stops_its_containers(server, workers):
    client = Client(server["HOLDOUT_URL"], "secret")
    run = queue(client, "while True: pass")
    wait(lambda: client.get(f"/runs/{run}/logs"))
    began = time.monotonic()
    assert call(server, "cancel", run)[1] == 0
    assert "Incomplete: 1 failed to run" in call(server, "show", run)[0]
    again = queue(client, "pass")
    wait(lambda: client.get(f"/runs/{again}")["jobs"][0]["state"] == "done", 20)
    wait(lambda: not sandbox.docker("ps", "-q", "--filter", f"label={sandbox.LABEL}").stdout.strip(), 20)
    assert time.monotonic() - began < 25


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


def test_a_run_that_no_worker_takes_says_so(monkeypatch, capsys):
    class Server:
        states = iter(["queued", "queued", "done"])

        def get(self, path):
            return [] if "logs" in path else {"jobs": [{"state": next(self.states), "tries": 0}]}

    monkeypatch.setattr(cli, "HINT", 0)
    cli.follow(Server(), "r")
    assert capsys.readouterr().err.count("No worker has started on this yet") == 1


def test_following_a_run_survives_a_server_restart(tmp_path):
    env = {"HOLDOUT_TOKEN": "secret", "HOLDOUT_URL": "http://127.0.0.1:8721"}
    args = ("serve", "--port", "8721", "--db", str(tmp_path / "f.db"))
    first, second = start(*args, env=env), None
    first.stdout.readline()
    client = Client(env["HOLDOUT_URL"], "secret")
    (tmp_path / "slow").mkdir()
    for name in suite(SUITE):
        (tmp_path / "slow" / f"{name}.py").write_text(SLOW if name == "merge-slots" else "")
    w = start("worker", str(SUITE), "--slots", "2", env=env)
    run = start("run", str(SUITE), "--name", "slow", "--submissions", str(tmp_path / "slow"), env=env)
    try:
        wait(lambda: any(client.get(f"/runs/{r['id']}/logs") for r in client.get("/runs")))
        first.kill()
        first.wait()
        second = start(*args, env=env)
        out = run.communicate(timeout=90)[0]
        assert run.returncode == 0 and "average pass rate over 6 tasks" in out, out
    finally:
        for proc in (first, second, w, run):
            proc and proc.kill()


def test_the_gate_holds_back_a_regression(server, workers, tmp_path):
    out, _ = call(server, "run", str(SUITE), "--name", "reference")
    good = re.search(r"Run (\w+)", out)[1]
    client = Client(server["HOLDOUT_URL"], "secret")
    for name in suite(SUITE):
        [answer] = client.get(f"/runs/{good}/answers/{name}/0")
        (tmp_path / f"{name}.py").write_text("print('cycle')" if name == "rollback-order" else answer["solution.py"])
    out, _ = call(server, "run", str(SUITE), "--name", "worse", "--submissions", str(tmp_path))
    bad = re.search(r"Run (\w+)", out)[1]

    out, code = call(server, "gate", good, bad)
    assert code == 1
    assert "rollback-order  100% to 0%" in out and "HOLD: 1 regression" in out
    assert call(server, "gate", good, good)[1] == 0


def test_a_saved_run_needs_no_server(server, workers, tmp_path):
    out, _ = call(server, "run", str(SUITE), "--name", "reference", "--attempts", "2")
    path = tmp_path / "reference" / "starter.json"
    path.parent.mkdir()
    assert call(server, "save", re.search(r"Run (\w+)", out)[1], str(path))[1] == 0
    alone = {"HOLDOUT_URL": "http://127.0.0.1:1"}
    assert call(alone, "show", str(path))[0].strip() in out
    assert "SHIP" in call(alone, "gate", str(path), str(path))[0]
    assert call(alone, "verify", str(SUITE), str(path)) == ("12 of 12 scores match\n", 0)

    saved = json.loads(path.read_text())
    more = [job | {"task": f"harder-{job['task']}", "tokens_in": 1000, "tokens_out": 2000} for job in saved["jobs"]]
    (path.parent / "harder.json").write_text(json.dumps(saved | {"suite": "another suite", "jobs": more}))
    out = call(alone, "show", str(path.parent))[0]
    assert "100% average pass rate over 12 tasks" in out
    assert "12,000 tokens in, 24,000 out, counted for 12 of 24 attempts" in out
    assert "SHIP" in call(alone, "gate", str(path.parent), str(path.parent))[0]
    assert "different suites" in call(alone, "gate", str(path.parent), str(path))[0]
    saved["jobs"][3]["answers"], saved["jobs"][4]["reward"] = [{"solution.py": "print('wrong')"}], 0
    saved["jobs"][5] |= {"answers": None, "reward": 0, "reason": "sandbox died"}
    path.write_text(json.dumps(saved))
    out, code = call(alone, "verify", str(SUITE), str(path))
    assert code == 1
    assert "merge-slots #1  scored 1, now scores 0\n  retry-after #0  scored 0, now scores 1\n10 of 12 scores match" in out

    path.write_text(json.dumps(saved | {"suite": "another version"}))
    assert "has changed since this run" in call(alone, "verify", str(SUITE), str(path))[0]


def test_an_attempt_the_model_gave_up_on_is_graded_the_same_again(tmp_path, capsys):
    """The model answers the first of three steps, then runs out of tokens."""
    projects = ROOT / "suites" / "projects"
    task = suite(projects)["event-log"]

    def gives_up(step, files):
        if files:
            raise NoAnswer("reply cut off at the token limit")
        return reference(task, step, files)

    grade = attempt(task, gives_up)
    job = {"task": task.name, "attempt": 0, "state": "done", "reward": grade.reward, "answers": grade.answers}
    path = tmp_path / "projects.json"
    path.write_text(json.dumps({"suite": digest(projects), "jobs": [job]}))
    assert cli.main(["verify", str(projects), str(path)]) == 0
    assert capsys.readouterr().out == "1 of 1 scores match\n"


def test_a_run_is_not_saved_before_it_finishes(server, tmp_path):
    run = queue(Client(server["HOLDOUT_URL"], "secret"), "")
    out, code = call(server, "save", run, str(tmp_path / "early.json"))
    assert code == 1 and "this run is incomplete: 1 queued" in out
    assert not (tmp_path / "early.json").exists()


def test_a_worker_can_use_its_own_token(server):
    token = call(server, "token", "add", "lagos-1")[0].strip()
    assert "lagos-1  added" in call(server, "token", "list")[0]
    proc = start("worker", str(SUITE), "--slots", "2", env={**server, "HOLDOUT_TOKEN": token})
    try:
        out, code = call(server, "run", str(SUITE), "--name", "reference")
        assert code == 0 and "100% average pass rate" in out
        assert "a worker's token can't do this" in call({**server, "HOLDOUT_TOKEN": token}, "list")[0]
        call(server, "token", "remove", "lagos-1")
        assert "bad token" in call({**server, "HOLDOUT_TOKEN": token}, "list")[0]
    finally:
        proc.kill()


def test_every_kind_of_answer_can_come_from_a_folder(server, tmp_path):
    """Two attempts at tasks with several files and several steps, one right and one wrong."""
    projects = ROOT / "suites" / "projects"
    proc = start("worker", str(projects), "--slots", "2", env=server)
    try:
        run = re.search(r"Run (\w+)", call(server, "run", str(projects), "--name", "reference")[0])[1]
        client = Client(server["HOLDOUT_URL"], "secret")
        for name, task in suite(projects).items():
            for step, answer in zip(task.steps, client.get(f"/runs/{run}/answers/{name}/0")):
                for path, text in answer.items():
                    for folder, content in (("right", text), ("wrong", "")):
                        target = tmp_path / folder / name / step.name / path
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text(content)
        out, code = call(server, "run", str(projects), "--name", "both", "--submissions", str(tmp_path / "right"), str(tmp_path / "wrong"))
        assert code == 0, out
        for line in ("event-log      1/2  read: failed", "flaky-service  1/2  failed", "split-bill     1/2  failed"):
            assert line in out
    finally:
        proc.kill()
