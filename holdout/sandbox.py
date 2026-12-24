"""Run code in a sealed container.

The container gets no host paths, no network unless the task asks for one, and hard
limits on memory, CPU, processes, output and time. It keeps three capabilities, all for
the grader: two to start the submission as an unprivileged user, and one to kill it when
it hangs. Files go in through stdin as a tar stream, so nothing on the host is mounted.
"""

from __future__ import annotations

import codecs
import functools
import io
import json
import os
import secrets
import subprocess
import tarfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import NamedTuple

LABEL = "holdout.expires"
GVISOR = "runsc"
STARTUP = 120


class SandboxError(RuntimeError):
    """The sandbox itself failed. This says nothing about the code under test."""


class SandboxDied(SandboxError):
    """The container started, then died without Holdout stopping it."""


class File(NamedTuple):
    data: bytes
    mode: int = 0o644


@dataclass(frozen=True)
class Limits:
    seconds: float = 30
    memory_mb: int = 256
    cpus: float = 1
    pids: int = 64
    scratch_mb: int = 64
    output_bytes: int = 256_000


@dataclass(frozen=True)
class Network:
    """What a container can reach. By default, nothing."""

    name: str = "none"
    hosts: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class Result:
    exit_code: int | None
    reply: str | None
    stopped: str | None
    seconds: float
    output: str = field(repr=False, default="")


# The nonce arrives on stdin and stays in an unexported shell variable, so code under
# test can't forge the reply line by printing one. `read` takes a byte at a time from a
# pipe and leaves the tar stream that follows it untouched.
_ENTRY = """
read -r nonce
tar -x -C / --no-same-owner -f - || exit 97
exec 3</dev/null
printf '%s ready\\n' "$nonce"
{script}
{{ read -r reply < {reply}; }} 2>/dev/null
printf '\\n%s %s\\n' "$nonce" "$reply"
"""


def docker(*args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def has(image: str) -> bool:
    return docker("image", "inspect", image).returncode == 0


@functools.cache
def runtime() -> str | None:
    """Pick gVisor if Docker has it, because it keeps code away from the host's kernel."""
    if chosen := os.environ.get("HOLDOUT_RUNTIME"):
        return chosen
    found = docker("info", "--format", "{{json .Runtimes}}")
    return GVISOR if found.returncode == 0 and GVISOR in (json.loads(found.stdout) or {}) else None


@functools.lru_cache(maxsize=32)
def starter(image: str) -> bytes:
    """Copy the image's own /app, which the sandbox covers with empty memory."""
    made = docker("create", "--pull", "never", "--label", f"{LABEL}={int(time.time()) + 300}", image, "true")
    if made.returncode:
        raise SandboxError(made.stderr.strip()[-400:])
    name = made.stdout.strip()
    try:
        copied = subprocess.run(["docker", "cp", f"{name}:/app", "-"], capture_output=True, timeout=300)
    finally:
        docker("rm", "--force", name)
    if copied.returncode and b"Could not find the file" not in copied.stderr:
        raise SandboxError(copied.stderr.decode(errors="replace").strip()[-400:])
    return copied.stdout


def _tar(files: dict[str, File], base: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        if base:
            with tarfile.open(fileobj=io.BytesIO(base)) as old:
                for item in old:
                    tar.addfile(item, old.extractfile(item) if item.isreg() else None)
        for path, file in files.items():
            info = tarfile.TarInfo(path.lstrip("/"))
            info.size, info.mode = len(file.data), file.mode
            tar.addfile(info, io.BytesIO(file.data))
    return buf.getvalue()


def seal(name: str, limits: Limits, network: Network, lifetime: float) -> list[str]:
    """Docker flags for every container Holdout starts, whatever it runs."""
    flags = [
        # Pulling an image here would use up the time limit.
        "--pull", "never", "--name", name, "--label", f"{LABEL}={int(time.time() + lifetime)}",
        "--network", network.name, "--ipc", "none", "--read-only",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m", "--cpus", str(limits.cpus),
        "--ulimit", "core=0:0",
        # The default log driver copies output to the host's disk with no size limit.
        "--log-driver", "none",
    ]
    if runtime() == GVISOR:
        # These limits count gVisor's own threads and files too, and it dies if it can't get
        # one. So give it room, and let it hold the submission to its limit from the inside.
        flags += ["--pids-limit", str(limits.pids + 500), "--ulimit", f"nproc={limits.pids}:{limits.pids}", "--ulimit", "nofile=65536:65536"]
    else:
        flags += ["--pids-limit", str(limits.pids), "--ulimit", "nofile=1024:1024"]
    if runtime():
        flags += ["--runtime", runtime()]
    for host, address in network.hosts.items():
        flags += ["--add-host", f"{host}:{address}"]
    for key, value in network.env.items():
        flags += ["--env", f"{key}={value}"]
    return flags


def _command(name: str, image: str, limits: Limits, network: Network, script: str, reply: str) -> list[str]:
    size = f"size={limits.scratch_mb}m"
    return [
        "docker", "run", "--interactive", *seal(name, limits, network, STARTUP + limits.seconds + 60),
        "--hostname", "sandbox", "--cap-add", "SETUID", "--cap-add", "SETGID", "--cap-add", "KILL",
        "--tmpfs", f"/tmp:rw,nosuid,nodev,mode=1777,{size}",
        "--tmpfs", f"/app:rw,nosuid,nodev,mode=755,{size}",
        "--tmpfs", f"/tests:rw,nosuid,nodev,mode=700,{size}",
        "--tmpfs", f"/solution:rw,nosuid,nodev,mode=700,{size}",
        "--tmpfs", "/setup:rw,nosuid,nodev,mode=700,size=4m",
        "--tmpfs", "/logs/verifier:rw,nosuid,nodev,mode=700,size=4m",
        "--workdir", "/app", "--env", "HOME=/tmp", "--env", "PYTHONDONTWRITEBYTECODE=1",
        "--entrypoint", "bash", image, "-c", _ENTRY.format(script=script, reply=reply),
    ]


def run(
    image: str,
    files: dict[str, File],
    script: str,
    limits: Limits = Limits(),
    *,
    base: bytes = b"",
    network: Network = Network(),
    reply: str = "/logs/verifier/reward.txt",
    on_output: Callable[[str], None] | None = None,
    cancelled: threading.Event | None = None,
) -> Result:
    """Run `script` with `files` in place, and return the first line of `reply`.

    The clock starts once the files are in place, so a slow start doesn't use up the
    time the code was promised.
    """
    name, nonce = f"holdout-{secrets.token_hex(8)}", secrets.token_hex(16)
    asked = time.monotonic()
    proc = subprocess.Popen(
        _command(name, image, limits, network, script, reply),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    stopped: list[str] = []
    ready: list[float] = []
    finished = threading.Event()

    def kill() -> None:
        # The container may not exist yet, so keep trying until `docker run` returns.
        while docker("kill", name).returncode and not finished.wait(0.2):
            pass

    def stop(why: str) -> None:
        if not stopped and not finished.is_set():
            stopped.append(why)
            # Docker won't finish a kill until the output pipe drains, and the caller
            # may be the thread that drains it.
            threading.Thread(target=kill, daemon=True).start()

    def watch() -> None:
        while not finished.wait(0.05):
            if cancelled is not None and cancelled.is_set():
                return stop("cancelled")
            if time.monotonic() > (ready[0] + limits.seconds if ready else asked + STARTUP):
                return stop("timeout")

    def feed() -> None:
        try:
            proc.stdin.write(nonce.encode() + b"\n" + _tar(files, base))
            proc.stdin.close()
        except BrokenPipeError:
            pass

    threads = [threading.Thread(target=f, daemon=True) for f in (watch, feed)]
    for t in threads:
        t.start()

    kept, size, answer, held = [], 0, None, ""
    marker, decode = nonce + " ", codecs.getincrementaldecoder("utf-8")("replace").decode
    try:
        while chunk := proc.stdout.read1(65536):
            size += len(chunk)
            if size > limits.output_bytes:
                stop("output limit")
                continue
            held += decode(chunk)
            # Hold back the last partial line so the nonce never reaches the logs.
            head, sep, held = held.rpartition("\n")
            lines = []
            for line in (head + sep).splitlines(keepends=True):
                if not line.startswith(marker):
                    lines.append(line)
                elif ready:
                    answer = line[len(marker):].strip()
                else:
                    ready.append(time.monotonic())
            text = "".join(lines)
            if text:
                kept.append(text)
                if on_output:
                    on_output(text)
        proc.wait()
    finally:
        finished.set()
        inspected = docker("inspect", "--format", "{{json .State}}", name)
        docker("rm", "--force", name)

    output = "".join(kept)
    state = json.loads(inspected.stdout) if inspected.returncode == 0 else {}
    if not ready and stopped != ["cancelled"]:
        why = (state.get("Error") or output + held).strip()[-400:]
        raise SandboxError(f"the container did not start: {why or 'no reason given'}")
    if answer is None and not stopped:
        if not state.get("OOMKilled"):
            raise SandboxDied(f"the container died with exit code {proc.returncode}")
        stopped.append("memory limit")
    return Result(
        exit_code=proc.returncode,
        reply=answer or None,
        stopped=stopped[0] if stopped else None,
        seconds=time.monotonic() - (ready[0] if ready else asked),
        output=output,
    )


def sweep() -> None:
    """Remove containers and networks left behind by a worker that died."""
    row = f'{{{{.ID}}}} {{{{.Label "{LABEL}"}}}}'
    for listing, remove in ((["ps", "--all"], ["rm", "--force"]), (["network", "ls"], ["network", "rm"])):
        listed = docker(*listing, "--filter", f"label={LABEL}", "--format", row)
        old = [line.split()[0] for line in listed.stdout.splitlines() if int(line.split()[1]) < time.time()]
        if old:
            docker(*remove, *old)
