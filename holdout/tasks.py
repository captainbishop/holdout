"""Load tasks written in Harbor's folder format.

    task.toml  instruction.md  environment/  tests/test.sh  solution/solve.sh

A task with several steps has an instruction.md, tests/ and solution/ for each one in
steps/<name>/. `submission` under `[metadata]` names the files the answer to a step is
made of, relative to /app.
"""

from __future__ import annotations

import hashlib
import ipaddress
import math
import os
import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

from . import sandbox
from .sandbox import File, Limits

# Settings that change a score. Anything else under these headings is refused, so a task
# can't quietly run without something it needs. `[agent]` and `artifacts` don't affect a
# score here.
SETTINGS = {
    "the top level": {
        "schema_version", "version", "source", "task", "metadata", "agent", "artifacts",
        "environment", "verifier", "solution", "steps", "multi_step_reward_strategy",
    },
    "[environment]": {
        "docker_image", "build_timeout_sec", "cpus", "memory_mb", "storage_mb", "network_mode", "allowed_hosts",
        "allow_internet", "os", "workdir", "env",
    },
    "[verifier]": {"timeout_sec", "network_mode", "allowed_hosts", "env"},
    "[solution]": set(),
    "[[steps]]": {"name", "agent", "verifier", "min_reward", "artifacts"},
    "[steps.verifier]": {"timeout_sec"},
}
HOST = re.compile(r"(\*\.)?([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)*[a-z0-9]([a-z0-9-]*[a-z0-9])?", re.I)
IMAGE = re.compile(r"\w[\w./:@-]*")
STEP = re.compile(r"\w[\w.-]*")


@dataclass(frozen=True)
class Step:
    """One instruction and its tests. `name` is empty when the task has a single step."""

    name: str
    folders: tuple[Path, ...]
    instruction: str
    submission: tuple[str, ...]
    seconds: float
    min_reward: float = 0

    def files(self, kind: str) -> dict[str, File]:
        """Read tests/, solution/ or workdir/, with the step's own files replacing shared ones."""
        found = {}
        for root in (folder / kind for folder in self.folders):
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    found[path.relative_to(root).as_posix()] = File(path.read_bytes())
        return found


@dataclass(frozen=True)
class Task:
    name: str
    path: Path
    steps: tuple[Step, ...]
    limits: Limits
    prebuilt: str | None = None
    hosts: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    last_step_only: bool = False
    submission_is_data: bool = False
    version: str = ""
    may_build: bool = True

    @property
    def compose(self) -> Path | None:
        path = self.path / "environment" / "docker-compose.yaml"
        return path if path.is_file() else None

    @property
    def image_name(self) -> str:
        return self.prebuilt or f"holdout-env:{digest(self.path / 'environment')[:16]}"

    def image(self) -> str:
        """Return the image's name, after building or pulling it if this machine doesn't have it."""
        name, env = self.image_name, self.path / "environment"
        if self.may_build and not sandbox.has(name):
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


def confine(suite: dict[str, Task], slots: int) -> dict[str, Task]:
    """Stop if a task needs anything outside the sandbox, or more than a fair share. Return the suite with image builds turned off."""
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") // 2**20 // slots
    for task in suite.values():
        limits, why = task.limits, None
        if task.compose or task.hosts:
            why = "needs a network"
        elif not sandbox.has(task.image_name):
            why = f"needs the image {task.image_name}, which isn't on this machine"
        elif limits.memory_mb > memory or limits.cpus > (os.cpu_count() or 1) or limits.seconds > 3600:
            why = f"asks for more than {memory} MB, {os.cpu_count()} CPUs or an hour"
        if why:
            raise SystemExit(f"{task.name} {why}, so it can't run with --untrusted")
    return {name: replace(task, may_build=False) for name, task in suite.items()}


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


def _hosts(env: dict, verifier: dict) -> tuple[str, ...]:
    """Read the network policy. Unlike Harbor, no policy means no network."""
    chosen = verifier if "network_mode" in verifier else env
    mode, hosts = chosen.get("network_mode", "no-network"), chosen.get("allowed_hosts", [])
    if mode == "public" or env.get("allow_internet"):
        raise ValueError('a submission can\'t have the whole internet; use network_mode = "allowlist" and name the hosts')
    if mode not in ("no-network", "allowlist") or bool(hosts) != (mode == "allowlist"):
        raise ValueError('network_mode is "no-network", or "allowlist" with allowed_hosts')
    for host in hosts:
        try:
            ipaddress.ip_network(host)
        except ValueError:
            if not HOST.fullmatch(host):
                raise ValueError(f"allowed_hosts has {host!r}, which isn't a host name, address or range") from None
    return tuple(hosts)


def _env(*tables: dict) -> tuple[tuple[str, str], ...]:
    found = {key: str(value) for table in tables for key, value in table.get("env", {}).items()}
    if copied := [key for key, value in found.items() if "${" in value]:
        raise ValueError(f"`{copied[0]}` copies a variable from the worker, and the submission could read it")
    return tuple(found.items())


def _submission(wanted: object, step: str) -> tuple[str, ...]:
    """Read `submission`: a file, a list of files, or a table with one of those for each step."""
    if isinstance(wanted, dict):
        wanted = wanted.get(step)
    names = tuple([wanted] if isinstance(wanted, str) else wanted or ())
    if not names or any(not n or n.startswith("/") or ".." in Path(n).parts for n in names):
        raise ValueError("`submission` under [metadata] must name one or more files relative to /app")
    return names


def _steps(path: Path, config: dict) -> list[Step]:
    wanted, verifier = config.get("metadata", {}).get("submission"), _check(config.get("verifier", {}), "[verifier]")
    listed = config.get("steps") or [{"name": ""}]
    steps = []
    for item in listed:
        name, own = item["name"], _check(_check(item, "[[steps]]").get("verifier", {}), "[steps.verifier]")
        if "steps" in config and not STEP.fullmatch(name):
            raise ValueError(f"a step can't be named {name!r}")
        folder = path / "steps" / name if name else path
        least = item.get("min_reward") or 0
        steps.append(Step(
            name=name,
            folders=(path, folder) if name else (path,),
            instruction=(folder / "instruction.md").read_text(),
            submission=_submission(wanted, name),
            seconds=_limit({**verifier, **own}, "timeout_sec", 60),
            min_reward=float(least["reward"] if isinstance(least, dict) else least),
        ))
        if "test.sh" not in steps[-1].files("tests"):
            raise ValueError(f"{'step ' + name + ': ' if name else ''}tests/test.sh is missing")
    return steps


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
    steps = _steps(path, config)
    return Task(
        name=path.name,
        path=path,
        steps=tuple(steps),
        limits=Limits(
            seconds=max(s.seconds for s in steps),
            memory_mb=int(_limit(env, "memory_mb", 256)),
            cpus=_limit(env, "cpus", 1),
            scratch_mb=int(_limit(env, "storage_mb", 64)),
        ),
        prebuilt=env.get("docker_image"),
        hosts=_hosts(env, config.get("verifier", {})),
        env=_env(env, config.get("verifier", {})),
        last_step_only=config.get("multi_step_reward_strategy", "mean") == "final",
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
