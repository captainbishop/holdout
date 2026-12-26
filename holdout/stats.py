"""Score runs and decide whether a candidate may replace a baseline."""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from math import comb


def _passes(run: dict) -> dict[str, list[bool]]:
    """Whether each finished attempt passed, by task."""
    seen = defaultdict(list)
    for job in run["jobs"]:
        if job["state"] == "done":
            seen[job["task"]].append(job["reward"] == 1)
    return seen


def rates(run: dict) -> dict[str, float]:
    """Pass rate per task over finished attempts."""
    return {task: sum(got) / len(got) for task, got in _passes(run).items()}


def chance(before: list[bool], after: list[bool]) -> float:
    """How often a drop at least this big would happen if both models were equally good.

    This is Fisher's exact test: deal the same passes and failures out at random, and count
    how often the candidate gets as few passes as it did.
    """
    old, new, passed = len(before), len(after), sum(before) + sum(after)
    return sum(comb(new, n) * comb(old, passed - n) for n in range(sum(after) + 1)) / comb(old + new, passed)


def problems(run: dict) -> list[str]:
    counts = defaultdict(int)
    for job in run["jobs"]:
        if job["state"] != "done":
            counts[job["state"]] += 1
    return [f"{n} {'failed to run' if state == 'error' else state}" for state, n in sorted(counts.items())]


def join(runs: list[dict]) -> dict:
    """Put runs of different suites together, so one verdict covers them all."""
    if not runs:
        raise ValueError("there are no saved runs in this folder")
    tasks = [task for run in runs for task in {job["task"] for job in run["jobs"]}]
    if len(set(tasks)) < len(tasks):
        raise ValueError(f"two runs in this folder have a task called {max(tasks, key=tasks.count)}")
    if len(runs) == 1:
        return runs[0]
    return {"suite": [run["suite"] for run in runs], "jobs": [job for run in runs for job in run["jobs"]]}


def interval(values: list[float], *, floor: float = 0, rounds: int = 10_000, seed: int = 0) -> tuple[float, float]:
    """95% bootstrap interval for the mean.

    Attempts at one task tend to pass or fail together, so this resamples tasks.
    Treating every attempt as independent would make the interval too narrow.

    When every task gives the same value, resampling can't show any doubt, so this uses
    the exact binomial bound for n results out of n. Six passes from six tasks fit a
    true rate as low as 54%.
    """
    rng, n = random.Random(seed), len(values)
    if len(set(values)) == 1:
        slack = 1 - 0.025 ** (1 / n)
        return max(floor, values[0] - slack), min(1, values[0] + slack)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(rounds))
    return means[int(rounds * 0.025)], means[int(rounds * 0.975) - 1]


@dataclass
class Verdict:
    ship: bool
    base: float
    candidate: float
    change: float
    low: float
    high: float
    regressions: list[tuple[str, float, float]]
    drops: list[tuple[str, float, float]]
    fixes: list[tuple[str, float, float]]
    chances: dict[str, float]
    blockers: list[str] = field(default_factory=list)


def compare(base: dict, candidate: dict) -> Verdict:
    """Block a release on any regression: a task the baseline always passed and the
    candidate failed at least once. A better average doesn't make up for it.

    A task the baseline sometimes failed can drop by chance, so one of those doesn't block
    a release. An average that fell by more than chance explains does.
    """
    if base["suite"] != candidate["suite"]:
        raise ValueError("these runs used different suites, or different versions of one")
    a, b = rates(base), rates(candidate)
    shared = sorted(a.keys() & b.keys())
    if not shared:
        raise ValueError("these runs have no finished tasks in common")
    blockers = [f"baseline incomplete: {p}" for p in problems(base)] + [f"candidate incomplete: {p}" for p in problems(candidate)]
    if a.keys() != b.keys():
        blockers.append("the runs cover different tasks")
    regressions = [(t, a[t], b[t]) for t in shared if a[t] == 1 and b[t] < 1]
    if regressions:
        blockers.append(f"{len(regressions)} regression{'s' * (len(regressions) > 1)}")
    changes = [b[t] - a[t] for t in shared]
    low, high = interval(changes, floor=-1)
    if high < 0:
        blockers.append("the average fell")
    mean = lambda d: sum(d[t] for t in shared) / len(shared)
    before, after = _passes(base), _passes(candidate)
    return Verdict(
        ship=not blockers, base=mean(a), candidate=mean(b), change=mean(b) - mean(a), low=low, high=high,
        regressions=regressions, drops=[(t, a[t], b[t]) for t in shared if b[t] < a[t] < 1],
        fixes=[(t, a[t], b[t]) for t in shared if a[t] < b[t]],
        chances={t: chance(before[t], after[t]) for t in shared if b[t] < a[t]}, blockers=blockers,
    )
