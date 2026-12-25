import json
import subprocess
import threading
import time

import pytest
from hostile import HOSTILE, PROBE

from holdout import sandbox
from holdout.sandbox import File, Limits

IMAGE = "python:3.13-slim"
pytestmark = pytest.mark.usefixtures("base_image")
# The submission takes the place of the script, so stopping it stops the container.
AS_NOBODY = (
    "exec python3 -c \"import os, sys; os.setgroups([]); os.setgid(65534); os.setuid(65534); "
    "os.execve(sys.executable, [sys.executable, '-I', '/app/p.py'], {})\""
)


@pytest.mark.parametrize("attack,expected", [
    ("eats memory", {"memory limit"}), ("fork bomb", {"timeout", "memory limit"}), ("floods stdout", {"output limit"}),
])
def test_resource_limits_are_what_stop_it(attack, expected):
    code = {"/app/p.py": File(HOSTILE[attack].encode())}
    for last in (False, False, True):
        try:
            result = sandbox.run(IMAGE, code, AS_NOBODY, Limits(seconds=6))
            break
        except sandbox.SandboxDied:
            # Docker sometimes misses the reason for a memory kill. A worker tries again then, so this does too.
            if last:
                raise
    assert result.stopped in expected


def test_what_code_can_see():
    lines = []
    with pytest.raises(sandbox.SandboxDied, match="exit code 0"):
        sandbox.run(IMAGE, {"/app/p.py": File(PROBE.encode())}, AS_NOBODY, on_output=lines.append)
    seen = json.loads("".join(lines))
    assert seen["uid"] == 65534
    assert seen["interfaces"] == ["lo"]
    assert seen["env"] == [] or seen["env"] == ["LC_CTYPE"]
    assert set(seen["caps"]) == {"0000000000000000"}
    assert seen["seccomp"] == ["2"]
    for blocked in ("internet", "cloud metadata", "docker socket", "mount", "root"):
        assert seen[blocked] != "allowed", blocked


def test_nonce_never_reaches_the_logs():
    lines = []
    result = sandbox.run(IMAGE, {}, "echo hello; echo 1 > /logs/verifier/reward.txt", on_output=lines.append)
    assert result.reply == "1"
    assert "".join(lines).strip() == "hello"


def test_a_missing_image_is_not_a_failing_answer():
    with pytest.raises(sandbox.SandboxError, match="holdout-no-such-image"):
        sandbox.run("holdout-no-such-image:0", {}, "true")


def test_a_broken_runtime_is_not_a_failing_answer(monkeypatch):
    monkeypatch.setattr(sandbox, "runtime", lambda: "no-such-runtime")
    with pytest.raises(sandbox.SandboxError, match="did not start"):
        sandbox.run(IMAGE, {}, "true")


def test_a_container_killed_from_outside_is_not_a_failing_answer(monkeypatch):
    names, command = [], sandbox._command
    monkeypatch.setattr(sandbox, "_command", lambda name, *rest: names.append(name) or command(name, *rest))

    def kill(text):
        threading.Thread(target=sandbox.docker, args=("kill", names[0])).start()

    with pytest.raises(sandbox.SandboxDied):
        sandbox.run(IMAGE, {}, "echo started; sleep 60", on_output=kill)


def test_cancelling_works_before_the_container_exists(monkeypatch):
    command = sandbox._command
    monkeypatch.setattr(sandbox, "_command", lambda *args: ["sh", "-c", 'sleep 1; exec "$@"', "sh", *command(*args)])
    cancelled = threading.Event()
    cancelled.set()
    began = time.monotonic()
    assert sandbox.run(IMAGE, {}, "sleep 30", cancelled=cancelled).stopped == "cancelled"
    assert time.monotonic() - began < 15


def test_a_letter_that_arrives_in_two_halves_is_kept():
    result = sandbox.run(IMAGE, {}, r"printf 'caf\303'; sleep 0.5; printf '\251\n'; echo 1 > /logs/verifier/reward.txt")
    assert result.output.strip() == "caf\u00e9"


def test_a_slow_start_does_not_use_up_the_time_limit(monkeypatch):
    pack = sandbox._tar
    monkeypatch.setattr(sandbox, "_tar", lambda *args: time.sleep(3) or pack(*args))
    result = sandbox.run(IMAGE, {}, "echo 1 > /logs/verifier/reward.txt", Limits(seconds=2))
    assert (result.reply, result.stopped) == ("1", None)
    assert result.seconds < 2


def test_sweep_removes_only_what_has_expired():
    made = {}
    for kind, create in (("ps", ["create", "--label", "{}", IMAGE, "true"]), ("network", ["network", "create", "--internal", "--label", "{}"])):
        for expires in (1, int(time.time()) + 600):
            label, name = f"{sandbox.LABEL}={expires}", f"holdout-sweep-{kind}-{expires}"
            args = [a.format(label) for a in create]
            made[kind, expires == 1] = subprocess.run(
                ["docker", *args, *([name] if kind == "network" else [])], check=True, capture_output=True, text=True).stdout[:12]
    sandbox.sweep()
    left = {kind: subprocess.run(["docker", *listing, "-q"], capture_output=True, text=True).stdout.split()
            for kind, listing in (("ps", ["ps", "-a"]), ("network", ["network", "ls"]))}
    subprocess.run(["docker", "rm", "-f", made["ps", False]], capture_output=True)
    subprocess.run(["docker", "network", "rm", made["network", False]], capture_output=True)
    for (kind, expired), name in made.items():
        assert (name in left[kind]) is not expired
