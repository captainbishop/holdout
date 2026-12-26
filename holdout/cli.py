from __future__ import annotations

import argparse
import json
import logging
import os
import secrets
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import sandbox, server, stats, tasks, worker
from .client import Client
from .grade import Answer, NoAnswer, attempt, reference
from .store import Store


# Seconds to wait before pointing out that no worker has taken a job.
HINT = 10


def pct(x: float) -> str:
    return f"{x:.0%}"


def when(at: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(at))


def show(run: dict) -> None:
    got, issues = stats.rates(run), stats.problems(run)
    width = max(len(j["task"]) for j in run["jobs"])
    by_task = {}
    for job in run["jobs"]:
        by_task.setdefault(job["task"], []).append(job)
    for task, jobs in by_task.items():
        why = sorted({j["reason"] for j in jobs if j["reason"] and j["reason"] != "passed"})
        done = sum(j["state"] == "done" for j in jobs)
        passed = sum(j["reward"] == 1 for j in jobs)
        print(f"  {task:<{width}}  {passed}/{done}  {', '.join(why)}".rstrip())
    if got:
        low, high = stats.interval(list(got.values()))
        print(f"\n{pct(sum(got.values()) / len(got))} average pass rate over {len(got)} tasks (95% interval {pct(low)} to {pct(high)})")
    if counted := [job for job in run["jobs"] if job.get("tokens_out") is not None]:
        sent, written = (sum(job[side] for job in counted) for side in ("tokens_in", "tokens_out"))
        some = "" if len(counted) == len(run["jobs"]) else f", counted for {len(counted)} of {len(run['jobs'])} attempts"
        print(f"{sent:,} tokens in, {written:,} out{some}")
    if issues:
        print("Incomplete: " + ", ".join(issues))


def patient(client: Client, path: str):
    """Ask the server, and give it a minute to come back if it's restarting."""
    end = time.monotonic() + 60
    while True:
        try:
            return client.get(path)
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(1)


def follow(client: Client, run: str) -> dict:
    after, partial, hint = 0, {}, time.monotonic() + HINT
    while True:
        found = patient(client, f"/runs/{run}")
        while batch := patient(client, f"/runs/{run}/logs?after={after}"):
            for line in batch:
                after, key = line["seq"], f"{line['task']} #{line['attempt']}"
                *whole, partial[key] = (partial.get(key, "") + line["text"]).split("\n")
                for text in filter(str.strip, whole):
                    print(f"[{key}] {text}", flush=True)
        if all(j["state"] in ("done", "error") for j in found["jobs"]):
            return found
        if hint and time.monotonic() > hint:
            hint = None
            if not any(j["tries"] for j in found["jobs"]):
                print("No worker has started on this yet. Check that one is running, and restart it if you've edited the suite.", file=sys.stderr, flush=True)
        time.sleep(0.25)


def find(client: Client, run: str) -> dict:
    """Read a run from a file that `holdout save` wrote, or ask the server for it.

    A folder of those files, one for each suite, counts as one run.
    """
    path = Path(run)
    if path.is_dir():
        return stats.join([json.loads(file.read_text()) for file in sorted(path.glob("*.json"))])
    return json.loads(path.read_text()) if path.is_file() else client.get(f"/runs/{run}")


def read_answers(folder: Path, task: tasks.Task) -> list[Answer]:
    """Read one attempt at a task from FOLDER/<task>/, laid out like /app.

    A task with several steps has a folder for each. A task with one step and one file
    can be FOLDER/<task> with the file's extension.
    """
    found = []
    for step in task.steps:
        short = folder / f"{task.name}{Path(step.submission[0]).suffix}"
        if len(task.steps) == len(step.submission) == 1 and short.is_file():
            files = {step.submission[0]: short}
        else:
            files = {name: folder / task.name / step.name / name for name in step.submission}
        for path in files.values():
            if not path.is_file():
                raise SystemExit(f"{path} is missing")
        found.append({name: path.read_text() for name, path in files.items()})
    return found


def cmd_serve(args) -> int:
    store = Store(args.db, lease=args.lease)
    web = server.make(
        store, args.host, args.port, os.environ.get("HOLDOUT_TOKEN"), cert=args.cert, key=args.key, plain_http=args.plain_http)
    print(f"Listening on {'https' if args.cert else 'http'}://{args.host}:{web.server_port}", flush=True)
    try:
        web.serve_forever()
    finally:
        store.close()
    return 0


def cmd_worker(args) -> int:
    worker.serve(args.client, args.suite, args.slots, once=args.once, untrusted=args.untrusted)
    return 0


def cmd_run(args) -> int:
    suite = tasks.suite(args.suite)
    body = {
        "id": secrets.token_hex(8), "name": args.name, "suite": tasks.digest(Path(args.suite).resolve()),
        "tasks": list(suite), "attempts": args.attempts, "solver": {"kind": "reference"},
    }
    if args.model:
        body["solver"] = {"kind": "model", "model": args.model, "max_tokens": args.max_tokens}
        if args.temperature is not None:
            body["solver"]["temperature"] = args.temperature
    elif args.submissions:
        body |= {"solver": {"kind": "given"}, "attempts": len(args.submissions)}
        body["answers"] = {name: [read_answers(Path(folder), task) for folder in args.submissions] for name, task in suite.items()}
    run = args.client.post("/runs", body)["id"]
    print(f"Run {run}", flush=True)
    if args.detach:
        return 0
    found = follow(args.client, run)
    print()
    show(found)
    return 1 if stats.problems(found) else 0


def cmd_show(args) -> int:
    show(find(args.client, args.id))
    return 0


def cmd_logs(args) -> int:
    follow(args.client, args.id)
    return 0


def cmd_cancel(args) -> int:
    if not args.client.post(f"/runs/{args.id}/cancel", {}):
        raise SystemExit(f"run {args.id} has nothing left to cancel")
    return 0


def cmd_list(args) -> int:
    for r in args.client.get("/runs"):
        print(f"{r['id']}  {when(r['created'])}  {r['passed']}/{r['jobs']} passed  {r['name']}")
    return 0


def cmd_gate(args) -> int:
    v = stats.compare(find(args.client, args.baseline), find(args.client, args.candidate))
    print(f"Baseline   {pct(v.base)}\nCandidate  {pct(v.candidate)}\nChange     {v.change:+.0%} (95% interval {v.low:+.0%} to {v.high:+.0%})")
    for title, rows in (("Regressions", v.regressions), ("Worse, but the baseline failed these too", v.drops), ("Improved", v.fixes)):
        if rows:
            print(f"\n{title}")
            for task, before, after in rows:
                likely = f"  ({pct(v.chances[task])} likely if nothing changed)" if task in v.chances else ""
                print(f"  {task}  {pct(before)} to {pct(after)}{likely}")
    print("\nSHIP" if v.ship else "\nHOLD: " + "; ".join(v.blockers))
    return 0 if v.ship else 1


def cmd_save(args) -> int:
    """Write a finished run to a file, with every answer in it."""
    run = args.client.get(f"/runs/{args.id}")
    if issues := stats.problems(run):
        raise SystemExit("this run is incomplete: " + ", ".join(issues))
    for job in run["jobs"]:
        job["answers"] = args.client.get(f"/runs/{args.id}/answers/{job['task']}/{job['attempt']}")
        # These two only mean something to the server the run came from.
        del job["id"], job["worker"]
    Path(args.file).write_text(json.dumps(run, indent=1) + "\n")
    return 0


def cmd_verify(args) -> int:
    """Grade the answers in a saved run again, and exit 1 if any score is different."""
    run, suite = json.loads(Path(args.file).read_text()), tasks.suite(args.suite)
    if run["suite"] != tasks.digest(Path(args.suite).resolve()):
        raise SystemExit(f"{args.suite} has changed since this run")

    def regrade(job: dict) -> float:
        # A job whose sandbox kept dying has no answers saved.
        answers = iter(job["answers"] or [])

        def saved(step: tasks.Step, files: Answer) -> Answer:
            # Nothing saved for a step means the model gave no answer, and that ended the attempt.
            if answer := next(answers, None):
                return answer
            raise NoAnswer("no answer was saved")

        return attempt(suite[job["task"]], saved).reward

    with ThreadPoolExecutor(args.slots) as pool:
        rewards = list(pool.map(regrade, run["jobs"]))
    different = [(job, reward) for job, reward in zip(run["jobs"], rewards) if reward != job["reward"]]
    for job, reward in different:
        print(f"  {job['task']} #{job['attempt']}  scored {job['reward']:g}, now scores {reward:g}")
    print(f"{len(rewards) - len(different)} of {len(rewards)} scores match")
    return 1 if different else 0


def cmd_token(args) -> int:
    if args.action == "list":
        for w in args.client.get("/workers"):
            print(f"{w['name']}  added {when(w['created'])}")
    elif not args.name:
        raise SystemExit(f"holdout token {args.action} needs a worker's name")
    elif args.action == "add":
        print(args.client.post("/workers", {"name": args.name})["token"])
    elif not args.client.delete(f"/workers/{args.name}"):
        raise SystemExit(f"there is no worker called {args.name}")
    return 0


def cmd_check(args) -> int:
    """Every reference solution must pass, and empty files must fail."""
    bad = 0
    for name, task in tasks.suite(args.suite).items():
        good = attempt(task, lambda step, files: reference(task, step, files))
        empty = attempt(task, lambda step, files: dict.fromkeys(step.submission, ""))
        fine = good.reward == 1 and empty.reward == 0
        bad += not fine
        print(f"  {name}  " + ("ok" if fine else f"reference {good.reason}, empty files {empty.reason}"))
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="holdout", description="Run evals on untrusted model code and gate releases on the results.")
    parser.add_argument("--url", default=os.environ.get("HOLDOUT_URL", "http://127.0.0.1:8700"), help="the server, or several separated by commas")
    sub = parser.add_subparsers(required=True, metavar="command")

    def add(name, func, text):
        p = sub.add_parser(name, help=text)
        p.set_defaults(func=func)
        return p

    p = add("serve", cmd_serve, "start the server that holds the queue")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8700)
    p.add_argument("--db", default=os.environ.get("HOLDOUT_DB", "holdout.db"), help="a SQLite file, or a postgresql:// address")
    p.add_argument("--lease", type=float, default=15, help="seconds before a silent worker loses its job")
    p.add_argument("--cert", help="certificate file for HTTPS")
    p.add_argument("--key", help="private key file for HTTPS")
    p.add_argument("--plain-http", action="store_true", help="let other machines connect without HTTPS")
    p = add("worker", cmd_worker, "run jobs from the queue")
    p.add_argument("suite")
    p.add_argument("--slots", type=int, default=os.cpu_count() or 1, help="jobs to run at once")
    p.add_argument("--once", action="store_true", help="exit when every job is finished")
    p.add_argument("--untrusted", action="store_true", help="refuse tasks that build, download or connect to anything")
    p.add_argument("--runtime", help="container runtime; the default is gVisor (runsc) if Docker has it")
    p = add("run", cmd_run, "queue a run and follow it")
    p.add_argument("suite")
    p.add_argument("--name", required=True)
    p.add_argument("--attempts", type=int, default=1, help="attempts at each task")
    p.add_argument("--max-tokens", type=int, default=16384, help="the most tokens a model can use for one reply (default 16384)")
    p.add_argument("--temperature", type=float, help="the default is the API's own")
    p.add_argument("--detach", action="store_true", help="queue the run and return")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--model", help="ask this model for each answer")
    source.add_argument("--submissions", metavar="FOLDER", nargs="+", help="grade files you already have, one folder for each attempt")
    add("list", cmd_list, "list runs")
    for name, func, text in (
        ("show", cmd_show, "show a run's results"), ("logs", cmd_logs, "follow a run's output"), ("cancel", cmd_cancel, "stop a run"),
    ):
        add(name, func, text).add_argument("id")
    p = add("gate", cmd_gate, "compare two runs and exit 1 if the candidate shouldn't ship")
    p.add_argument("baseline")
    p.add_argument("candidate")
    p = add("save", cmd_save, "write a finished run to a file that show, gate and verify can read")
    p.add_argument("id")
    p.add_argument("file")
    p = add("verify", cmd_verify, "grade a saved run's answers again and exit 1 if any score is different")
    p.add_argument("suite")
    p.add_argument("file")
    p.add_argument("--slots", type=int, default=os.cpu_count() or 1, help="answers to grade at once")
    p.add_argument("--runtime", help="container runtime; the default is gVisor (runsc) if Docker has it")
    p = add("token", cmd_token, "give a worker its own token, or take it away")
    p.add_argument("action", choices=("add", "list", "remove"))
    p.add_argument("name", nargs="?")
    p = add("check", cmd_check, "check that reference solutions pass and empty files fail")
    p.add_argument("suite")
    p.add_argument("--runtime", help="container runtime; the default is gVisor (runsc) if Docker has it")

    args = parser.parse_args(argv)
    args.client = Client(args.url, os.environ.get("HOLDOUT_TOKEN"))
    if getattr(args, "runtime", None):
        os.environ["HOLDOUT_RUNTIME"] = args.runtime
        sandbox.runtime.cache_clear()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except (RuntimeError, ValueError, OSError) as err:
        print(f"holdout: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
