"""Load tasks written in Harbor's folder format.

    task.toml  instruction.md  environment/  tests/test.sh  solution/solve.sh

`submission` under `[metadata]` names the files the answer is made of, relative to /app.
"""

from __future__ import annotations

import hashlib
import math
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import sandbox
from .sandbox import File, Limits

# Settings that change a score. Anything else under these headings is refused, so a task
# can't quietly run without something it needs. `[agent]` and `artifacts` don't affect a
# score here.
SETTINGS = {
    "the top level": {
        "schema_version", "version", "source", "task", "metadata", "agent", "artifacts",
        "environment", "verifier", "solution",
    },
    "[environment]": {
        "docker_image", "build_timeout_sec", "cpus", "memory_mb", "storage_mb", "os", "workdir",
    },
    "[verifier]": {"timeout_sec"},
    "[solution]": set(),
}
IMAGE = re.compile(r"\w[\w./:@-]*")


@dataclass(frozen=True)
class Step:
    """An instruction and its tests."""

    path: Path
    instruction: str
    submission: tuple[str, ...]
    seconds: float

    def files(self, kind: str) -> dict[str, File]:
        """Read the files in tests/ or solution/."""
        root = self.path / kind
        return {p.relative_to(root).as_posix(): File(p.read_bytes()) for p in sorted(root.rglob("*")) if p.is_file()}


@dataclass(frozen=True)
class Task:
    name: str
    path: Path
    steps: tuple[Step, ...]
    limits: Limits
    prebuilt: str | None = None
    submission_is_data: bool = False
    version: str = ""

    @property
    def image_name(self) -> str:
        return self.prebuilt or f"holdout-env:{digest(self.path / 'environment')[:16]}"

    def image(self) -> str:
        """Return the image's name, after building or pulling it if this machine doesn't have it."""
        name, env = self.image_name, self.path / "environment"
        if not sandbox.has(name):
            make(name, None if self.prebuilt else ["--file", str(env / "Dockerfile"), str(env)])
        return name

    def check_version(self) -> None:
        """Every attempt reads the tests from disk, so make sure they're still the ones the worker started with."""
        if digest(self.path) != self.version:
            raise RuntimeError("the task was edited after this worker started, so restart the worker")


def make(image: str, build: list[str] | None) -> None:
    """Build an image, or pull it if there is nothing to build."""
    step = ["build", "--quiet", "--tag", image, *build] if build else ["pull", "--quiet", image]
    made = sandbox.docker(*step, timeout=1800)
    if made.returncode:
        raise RuntimeError(f"docker {step[0]} failed for {image}: {made.stderr.strip()[-400:]}")


def digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            data = p.read_bytes()
            h.update(f"{p.relative_to(root).as_posix()}\0{len(data)}\0".encode())
            h.update(data)
    return h.hexdigest()


def _check(table: dict, heading: str) -> dict:
    if unknown := sorted(table.keys() - SETTINGS[heading]):
        raise ValueError(f"Holdout doesn't support `{unknown[0]}` under {heading}")
    return table


def _limit(table: dict, key: str, default: float) -> float:
    """Read a limit. Docker takes zero to mean no limit, so it isn't allowed."""
    value = table.get(key, default)
    if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"`{key}` must be a number above zero")
    return value


def _submission(wanted: object) -> tuple[str, ...]:
    """Read `submission`: a file, or a list of files."""
    names = tuple([wanted] if isinstance(wanted, str) else wanted or ())
    if not names or any(not n or n.startswith("/") or ".." in Path(n).parts for n in names):
        raise ValueError("`submission` under [metadata] must name one or more files relative to /app")
    return names


def _load(path: Path) -> Task:
    for p in path.rglob("*"):
        if p.is_symlink() and not p.resolve().is_relative_to(path):
            raise ValueError(f"{p.relative_to(path)} links to a file outside the task")
    config = _check(tomllib.loads((path / "task.toml").read_text()), "the top level")
    env, meta = _check(config.get("environment", {}), "[environment]"), config.get("metadata", {})
    _check(config.get("solution", {}), "[solution]")
    if env.get("os", "linux").lower() != "linux" or env.get("workdir", "/app") != "/app":
        raise ValueError("tasks run on Linux, in /app")
    if "docker_image" in env and not IMAGE.fullmatch(env["docker_image"]):
        raise ValueError(f"{env['docker_image']!r} isn't the name of an image")
    step = Step(
        path=path,
        instruction=(path / "instruction.md").read_text(),
        submission=_submission(meta.get("submission")),
        seconds=_limit(_check(config.get("verifier", {}), "[verifier]"), "timeout_sec", 60),
    )
    if "test.sh" not in step.files("tests"):
        raise ValueError("tests/test.sh is missing")
    return Task(
        name=path.name,
        path=path,
        steps=(step,),
        limits=Limits(
            seconds=step.seconds,
            memory_mb=int(_limit(env, "memory_mb", 256)),
            cpus=_limit(env, "cpus", 1),
            scratch_mb=int(_limit(env, "storage_mb", 64)),
        ),
        prebuilt=env.get("docker_image"),
        submission_is_data=bool(meta.get("submission_is_data")),
        version=digest(path),
    )


def load(path: Path) -> Task:
    try:
        return _load(path.resolve())
    except (ValueError, TypeError, KeyError, OSError) as err:
        raise ValueError(f"{path.name}: {err}") from None


def suite(root: str | Path) -> dict[str, Task]:
    root = Path(root).resolve()
    found = {p.parent.name: load(p.parent) for p in sorted(root.glob("*/task.toml"))}
    if not found:
        raise ValueError(f"no tasks in {root}")
    return found
