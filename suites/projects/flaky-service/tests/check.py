"""Run the client once as an unprivileged user and compare what it prints with the real total."""

import os
import random
import signal
import subprocess
import sys

NOBODY = 65534
values = random.Random(7)
wanted = f"47 {sum(values.randrange(1, 10**12) for _ in range(47))}"
proc = subprocess.Popen(
    [sys.executable, "-I", "/app/client.py"],
    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, user=NOBODY, group=NOBODY, extra_groups=[],
    start_new_session=True, cwd="/tmp", env={"API_URL": os.environ["API_URL"]},
)
try:
    out, err = proc.communicate(timeout=30)
    ok, note = out.strip() == wanted, err.strip().splitlines()[-1:] or ["wrong answer"]
except subprocess.TimeoutExpired:
    os.killpg(proc.pid, signal.SIGKILL)
    ok, note = False, ["took more than 30 seconds"]
print("ok" if ok else note[0][:200], flush=True)
with open("/logs/verifier/reward.txt", "w") as f:
    f.write("1\n" if ok else "0\n")
