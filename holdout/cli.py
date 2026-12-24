from __future__ import annotations

import argparse
import os
import sys

from . import sandbox, tasks
from .grade import attempt, reference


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
    sub = parser.add_subparsers(required=True, metavar="command")

    def add(name, func, text):
        p = sub.add_parser(name, help=text)
        p.set_defaults(func=func)
        return p

    p = add("check", cmd_check, "check that reference solutions pass and empty files fail")
    p.add_argument("suite")
    p.add_argument("--runtime", help="container runtime; the default is gVisor (runsc) if Docker has it")

    args = parser.parse_args(argv)
    if getattr(args, "runtime", None):
        os.environ["HOLDOUT_RUNTIME"] = args.runtime
        sandbox.runtime.cache_clear()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except (RuntimeError, ValueError, OSError) as err:
        print(f"holdout: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
