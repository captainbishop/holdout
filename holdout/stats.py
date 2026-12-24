"""Score runs."""

from __future__ import annotations

import random
from collections import defaultdict


def rates(run: dict) -> dict[str, float]:
    """Pass rate per task over finished attempts."""
    seen = defaultdict(list)
    for job in run["jobs"]:
        if job["state"] == "done":
            seen[job["task"]].append(job["reward"] == 1)
    return {task: sum(got) / len(got) for task, got in seen.items()}


def problems(run: dict) -> list[str]:
    counts = defaultdict(int)
    for job in run["jobs"]:
        if job["state"] != "done":
            counts[job["state"]] += 1
    return [f"{n} {'failed to run' if state == 'error' else state}" for state, n in sorted(counts.items())]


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
