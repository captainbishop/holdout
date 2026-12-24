from __future__ import annotations

import argparse
import logging
import os
import sys

from . import sandbox, server, tasks, worker
from .client import Client
from .grade import attempt, reference
from .store import Store


def cmd_serve(args) -> int:
    store = Store(args.db, lease=args.lease)
    web = server.make(store, args.host, args.port, os.environ.get("HOLDOUT_TOKEN"))
    print(f"Listening on http://{args.host}:{web.server_port}", flush=True)
    try:
        web.serve_forever()
    finally:
        store.close()
    return 0


def cmd_worker(args) -> int:
    worker.serve(args.client, args.suite, args.slots, once=args.once)
    return 0


def cmd_check(args) -> int:
    """Every reference solution must pass, and empty files must fail."""
    bad = 0
    for name, task in tasks.suite(args.suite).items():
        good = attempt(task, lambda step, files: reference(task, step, files))
        empty = attempt(task, lambda step, files: {step.submission: ""})
        fine = good.reward == 1 and empty.reward == 0
        bad += not fine
        print(f"  {name}  " + ("ok" if fine else f"reference {good.reason}, empty files {empty.reason}"))
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="holdout", description="Run evals on untrusted model code and gate releases on the results.")
    parser.add_argument("--url", default=os.environ.get("HOLDOUT_URL", "http://127.0.0.1:8700"))
    sub = parser.add_subparsers(required=True, metavar="command")

    def add(name, func, text):
        p = sub.add_parser(name, help=text)
        p.set_defaults(func=func)
        return p

    p = add("serve", cmd_serve, "start the server that holds the queue")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8700)
    p.add_argument("--db", default="holdout.db")
    p.add_argument("--lease", type=float, default=15, help="seconds before a silent worker loses its job")
    p = add("worker", cmd_worker, "run jobs from the queue")
    p.add_argument("suite")
    p.add_argument("--slots", type=int, default=os.cpu_count() or 1, help="jobs to run at once")
    p.add_argument("--once", action="store_true", help="exit when every job is finished")
    p.add_argument("--runtime", help="container runtime; the default is gVisor (runsc) if Docker has it")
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
