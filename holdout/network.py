"""Give an attempt its own private network, with the services and hosts its task needs.

Services come from the task's docker-compose.yaml and run as sealed as the submission.
Hosts are reached through a proxy, the only container with a route to the outside.
"""

from __future__ import annotations

import json
import os
import secrets
import shlex
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from . import proxy, sandbox
from .sandbox import LABEL, STARTUP, Limits, Network, SandboxError, docker
from .tasks import Task, digest, make

PROXY_IMAGE = "python:3.13-slim"
OUTSIDE = "bridge"
GATEWAY = "com.docker.network.bridge.gateway_mode_ipv4"
MODEL_TIME = 900

# Compose settings that keep a service inside the sandbox. Holdout refuses the rest.
MAIN = {"image", "build", "command", "environment", "depends_on", "networks", "expose"}
SERVICE = MAIN | {"entrypoint", "working_dir", "user", "tmpfs", "healthcheck"}


def read_compose(path: Path) -> dict[str, dict]:
    """Have Docker Compose parse the file, and return its services in the order to start them."""
    main = json.dumps({"services": {"main": {"image": "main"}}})
    # A Compose file can read any environment variable it is shown, so show it none.
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME") or k.startswith("DOCKER_")}
    read = subprocess.run(
        ["docker", "compose", "--project-directory", str(path.parent), "--file", "-", "--file", str(path),
         "config", "--format", "json", "--no-env-resolution"],
        input=main, capture_output=True, text=True, timeout=60, env=env,
    )
    if read.returncode:
        raise ValueError(f"docker-compose.yaml: {read.stderr.strip()[-400:]}")
    config = json.loads(read.stdout)
    services = config["services"]
    refused = [f"top-level {key}" for key in ("volumes", "secrets", "configs") if config.get(key)]
    refused += [f"the network {name}" for name in config.get("networks", {}) if name != "default"]
    for name, service in services.items():
        used = {key for key, value in service.items() if value not in (None, [], {})}
        refused += [f"{key} in {name}" for key in sorted(used - (MAIN if name == "main" else SERVICE))]
    if refused:
        raise ValueError(f"docker-compose.yaml: Holdout doesn't support {', '.join(refused)}")

    order: dict[str, dict] = {}

    def visit(name: str) -> None:
        for needed in services[name].get("depends_on") or {}:
            visit(needed)
        order[name] = services[name]

    for name in services:
        visit(name)
    return order


def _image(name: str, service: dict, env: Path) -> str:
    build = service.get("build")
    image = f"holdout-env:{digest(env)[:16]}-{name}" if build else service["image"]
    if sandbox.has(image):
        return image
    if not build:
        make(image, None)
        return image
    context = Path(build["context"]).resolve()
    recipe = (context / build.get("dockerfile", "Dockerfile")).resolve()
    if not context.is_relative_to(env) or not recipe.is_relative_to(env) or build.keys() - {"context", "dockerfile", "args", "target"}:
        raise ValueError(f"docker-compose.yaml: {name} must be built from a folder in environment/, with only a dockerfile, args and a target")
    args = [f"--build-arg={key}={value}" for key, value in (build.get("args") or {}).items() if value is not None]
    target = [f"--target={build['target']}"] if build.get("target") else []
    make(image, ["--file", str(recipe), *args, *target, str(context)])
    return image


def _healthcheck(check: dict) -> list[str]:
    test = check.get("test") or []
    if check.get("disable") or test == ["NONE"]:
        return ["--no-healthcheck"]
    flags = ["--health-cmd", test[1] if test[0] == "CMD-SHELL" else shlex.join(test[1:])] if test else []
    for key in ("interval", "timeout", "retries", "start_period", "start_interval"):
        if check.get(key):
            flags += [f"--health-{key.replace('_', '-')}", str(check[key])]
    return flags


def _wait(container: str, what: str, ready: Callable[[dict], bool]) -> None:
    end = time.monotonic() + STARTUP
    while time.monotonic() < end:
        state = json.loads(docker("inspect", "--format", "{{json .State}}", container).stdout)
        if ready(state):
            return
        if not state["Running"]:
            break
        time.sleep(0.1)
    logs = docker("logs", "--tail", "20", container)
    raise SandboxError(f"{what} did not start: {(state['Error'] + logs.stdout + logs.stderr).strip()[-400:]}")


def _healthy(state: dict) -> bool:
    return state["Running"] and (state.get("Health") or {}).get("Status", "healthy") == "healthy"


def _address(container: str, network: str) -> str:
    return docker("inspect", "--format", f'{{{{(index .NetworkSettings.Networks "{network}").IPAddress}}}}', container).stdout.strip()


def _do(*args: str) -> None:
    done = docker(*args, timeout=STARTUP)
    if done.returncode:
        raise SandboxError(f"docker {args[0]} failed: {done.stderr.strip()[-400:]}")


def _create(name: str, lifetime: float) -> None:
    end = time.monotonic() + STARTUP
    # `isolated` keeps this machine off the network. Without it, code could reach the host.
    flags = ["--internal", "--opt", f"{GATEWAY}=isolated", "--label", f"{LABEL}={int(time.time() + lifetime)}"]
    while (made := docker("network", "create", *flags, name)).returncode:
        # Docker has room for about 30 networks by default. Wait for another attempt to end.
        if "address pool" not in made.stderr or time.monotonic() > end:
            raise SandboxError(f"docker network create failed: {made.stderr.strip()[-400:]}")
        time.sleep(1)
    # An older Docker ignores the option, and says so only by giving the host an address.
    config = json.loads(docker("network", "inspect", "--format", "{{json .IPAM.Config}}", name).stdout)
    if any(pool.get("Gateway") for pool in config):
        docker("network", "rm", name)
        raise SandboxError("this version of Docker can't keep a network apart from the host; update it to run tasks with services")


@contextmanager
def connect(task: Task) -> Iterator[Network]:
    """Start what the task needs, and remove it afterwards."""
    if not task.compose and not task.hosts:
        yield Network(env=dict(task.env))
        return

    services = read_compose(task.compose) if task.compose else {}
    name = f"holdout-{secrets.token_hex(8)}"
    lifetime = 300 + sum(STARTUP + MODEL_TIME + step.seconds for step in task.steps)
    logs = ["--log-driver", "local", "--log-opt", "max-size=1m"]
    hosts: dict[str, str] = {}
    env = dict(task.env)
    started: list[str] = []
    _create(name, lifetime)
    try:
        if task.hosts:
            if not sandbox.has(PROXY_IMAGE):
                make(PROXY_IMAGE, None)
            container = f"{name}-proxy"
            started.append(container)
            _do("create", *sandbox.seal(container, Limits(memory_mb=128), Network(OUTSIDE), lifetime), *logs, "--user", "65534:65534",
                PROXY_IMAGE, "python3", "-I", "-c", Path(proxy.__file__).read_text(), *task.hosts)
            _do("network", "connect", name, container)
            _do("start", container)
            _wait(container, "the proxy", lambda state: "ready" in docker("logs", container).stdout)
            url = f"http://{_address(container, name)}:{proxy.PORT}"
            env |= {key: url for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")}
            env |= {key: ",".join(services) for key in ("NO_PROXY", "no_proxy")}

        for service, spec in services.items():
            own = {key: str(value) for key, value in (spec.get("environment") or {}).items() if value is not None}
            if service == "main":
                env |= own
                continue
            container = f"{name}-{service}"
            flags = [
                *sandbox.seal(container, task.limits, Network(name, hosts, env | own), lifetime), *logs, "--hostname", service,
                "--tmpfs", f"/tmp:rw,nosuid,nodev,mode=1777,size={task.limits.scratch_mb}m",
                *(f"--tmpfs={folder}" for folder in spec.get("tmpfs") or []),
                *_healthcheck(spec.get("healthcheck") or {}),
            ]
            entrypoint, command = spec.get("entrypoint") or [], spec.get("command") or []
            for flag, value in (("--user", spec.get("user")), ("--workdir", spec.get("working_dir")), ("--entrypoint", entrypoint[:1])):
                if value:
                    flags += [flag, value if isinstance(value, str) else value[0]]
            started.append(container)
            _do("run", "--detach", *flags, _image(service, spec, task.path / "environment"), *entrypoint[1:], *command)
            _wait(container, f"the service {service}", _healthy)
            hosts[service] = _address(container, name)
        yield Network(name, hosts, env)
    finally:
        if started:
            docker("rm", "--force", *started)
        docker("network", "rm", name)
