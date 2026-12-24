"""Run the submission on each case as an unprivileged user and write the reward."""

import json
import os
import signal
import subprocess
import sys

NOBODY = 65534
cases = json.load(open("/tests/cases.json"))
passed = 0
for i, case in enumerate(cases, 1):
    proc = subprocess.Popen(
        [sys.executable, "-I", "/app/solution.py"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        user=NOBODY, group=NOBODY, extra_groups=[], start_new_session=True, cwd="/tmp", env={},
    )
    try:
        out, err = proc.communicate(case["in"], timeout=5)
        ok, note = out.split() == case["out"].split(), err.strip().splitlines()[-1:] or ["wrong answer"]
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        ok, note = False, ["took more than 5 seconds"]
    passed += ok
    print(f"case {i}: " + ("ok" if ok else note[0][:200]), flush=True)
with open("/logs/verifier/reward.txt", "w") as f:
    f.write("1\n" if passed == len(cases) else "0\n")
print(f"{passed} of {len(cases)} cases passed", flush=True)
