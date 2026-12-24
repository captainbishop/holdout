"""Turn answers into a reward."""

from __future__ import annotations

import io
import json
import math
import shlex
import tarfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from . import sandbox
from .sandbox import File
from .tasks import Step, Task

# The files that make up the answer to one step, by path relative to /app.
Answer = dict[str, str]
# Given a step and the files from the steps before it, return the answer.
Solver = Callable[[Step, Answer], Answer]


class NoAnswer(Exception):
    """The model gave no answer to grade, so the step scores zero."""


# Harbor also lets a test write several scores to reward.json. The one named `reward` counts.
_TEST = """cd /app
bash /tests/test.sh <&3
cd /logs/verifier
[ -e reward.txt ] || [ ! -e reward.json ] || tr -d '\\n' < reward.json > reward.txt"""


@dataclass(frozen=True)
class Grade:
    reward: float
    reason: str
    seconds: float
    answers: list[Answer] = field(default_factory=list, repr=False)


def grade(
    task: Task,
    step: Step,
    answer: Answer,
    *,
    on_output: Callable[[str], None] | None = None,
    cancelled: threading.Event | None = None,
) -> Grade:
    """Run a step's tests against `answer`.

    Anything the submission can cause scores zero: a hang, a crash, a flood of output.
    Only a fault in the sandbox raises, so broken code can't pass itself off as an
    infrastructure error and drop out of the score.
    """
    # Root owns the submission but can't read it, so a test that loads it into its own
    # process gets an error. Only an unprivileged process can run it.
    mode = 0o644 if task.submission_is_data else 0o004
    files = {f"/app/{path}": File(text.encode(), mode) for path, text in answer.items()}
    files |= {f"/tests/{path}": file for path, file in step.files("tests").items()}
    image = task.image()
    result = sandbox.run(
        image,
        files,
        _TEST,
        replace(task.limits, seconds=step.seconds),
        base=sandbox.starter(image),
        on_output=on_output,
        cancelled=cancelled,
    )
    if result.stopped:
        return Grade(0.0, result.stopped, result.seconds)
    reply = result.reply or ""
    try:
        reward = float(json.loads(reply)["reward"] if reply.startswith("{") else reply)
    except (KeyError, TypeError, ValueError):
        return Grade(0.0, "no reward written", result.seconds)
    if not math.isfinite(reward) or not 0 <= reward <= 1:
        return Grade(0.0, "reward out of range", result.seconds)
    return Grade(reward, "passed" if reward == 1 else "failed", result.seconds)


def attempt(
    task: Task,
    solver: Solver,
    *,
    on_output: Callable[[str], None] | None = None,
    cancelled: threading.Event | None = None,
) -> Grade:
    """Get an answer to the task and grade it."""
    [step] = task.steps
    try:
        answer = solver(step, {})
    except NoAnswer as err:
        return Grade(0.0, str(err), 0.0, [{}])
    return replace(grade(task, step, answer, on_output=on_output, cancelled=cancelled), answers=[answer])


def reference(task: Task, step: Step, files: Answer) -> Answer:
    """Run the step's own solution and return the files it leaves in /app."""
    before = {f"/app/{path}": File(text.encode()) for path, text in files.items()}
    before |= {f"/solution/{path}": file for path, file in step.files("solution").items()}
    names = " ".join(shlex.quote(name) for name in step.submission)
    # Hex keeps an archive on the single line the sandbox returns.
    script = f"bash /solution/solve.sh <&3 && tar -c -C /app -- {names} | od -An -v -tx1 | tr -d ' \\n' > /logs/verifier/out"
    limits = replace(task.limits, seconds=step.seconds, output_bytes=32_000_000)
    image = task.image()
    result = sandbox.run(image, before, script, limits, base=sandbox.starter(image), reply="/logs/verifier/out")
    if not result.reply:
        raise RuntimeError(f"{task.name}: solution/solve.sh didn't write {names}: {result.output[-300:]}")
    with tarfile.open(fileobj=io.BytesIO(bytes.fromhex(result.reply))) as tar:
        return {name: tar.extractfile(name).read().decode() for name in step.submission}
