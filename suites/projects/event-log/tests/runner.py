"""Run programs from the submission as an unprivileged user and write the reward."""

import os
import signal
import subprocess
import sys

NOBODY = 65534


def check(cases):
    passed = 0
    for name, args, given, wanted in cases:
        proc = subprocess.Popen(
            [sys.executable, *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            user=NOBODY, group=NOBODY, extra_groups=[], start_new_session=True, cwd="/app", env={},
        )
        try:
            out, err = proc.communicate(given, timeout=5)
            ok, note = out.strip() == wanted, err.strip().splitlines()[-1:] or ["wrong answer"]
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            ok, note = False, ["took more than 5 seconds"]
        passed += ok
        print(f"{name}: " + ("ok" if ok else note[0][:200]), flush=True)
    with open("/logs/verifier/reward.txt", "w") as f:
        f.write("1\n" if passed == len(cases) else "0\n")
