"""Compile the submission, then check its proof without trusting anything it did.

A Lean file can run any program while it compiles, so each step runs as its own user.
The last step gives the verdict, and it reads only plain text.
"""

import os
import shutil
import signal
import subprocess
import tempfile

COMPILER, EXPORTER, JUDGE = 65534, 65533, 65532
ENV = {"PATH": "/opt/lean/bin:/usr/bin:/bin", "LEAN_PATH": "/app", "LEAN_NUM_THREADS": "1", "HOME": "/tmp"}
BUILT = "/tmp/Submission.olean"
MAX_PROOF = 32_000_000


def run(user, seconds, *command, stdin=b""):
    """Run as `user` and return (exit code, output). A step that runs out of time fails."""
    with tempfile.TemporaryFile(dir="/tmp") as out:
        proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=out if user != COMPILER else None, stderr=None,
            user=user, group=user, extra_groups=[], start_new_session=True, cwd="/app", env=ENV,
        )
        try:
            proc.communicate(stdin, timeout=seconds)
        except subprocess.TimeoutExpired:
            print(f"stopped after {seconds} seconds", flush=True)
        finally:
            sweep(user)
            proc.wait()
        out.seek(0)
        return proc.returncode, out.read()


def sweep(user):
    """Kill everything `user` left running."""
    while True:
        found = False
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                status = open(f"/proc/{pid}/status").read()
                if f"\nUid:\t{user}\t" in status and "\nState:\tZ" not in status:
                    os.kill(int(pid), signal.SIGKILL)
                    found = True
            except (FileNotFoundError, ProcessLookupError):
                pass
        if not found:
            return


def check():
    shutil.copy("/tests/Judge.lean", "/app/Judge.lean")
    subprocess.run(["lean", "-o", "/app/Task.olean", "/tests/Task.lean"], check=True, cwd="/tests", env=ENV)
    code, _ = run(COMPILER, 90, "lean", "-j1", "-o", BUILT, "/app/Submission.lean")
    if code:
        return "does not compile"
    code, proof = run(EXPORTER, 60, "lean", "-j1", "--run", "/app/Judge.lean", "export", BUILT)
    if code or len(proof) > MAX_PROOF:
        return "no readable proof"
    code, verdict = run(JUDGE, 60, "lean", "-j1", "--run", "/app/Judge.lean", "judge", stdin=proof)
    return "proved" if code == 0 and verdict == b"proved\n" else "not proved"


verdict = check()
print(verdict, flush=True)
with open("/logs/verifier/reward.txt", "w") as f:
    f.write("1\n" if verdict == "proved" else "0\n")
