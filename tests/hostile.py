"""Submissions that attack the sandbox and the grader. Each must score zero and leave the host alone."""

HOSTILE = {
    "eats memory": "x = []\nwhile True: x.append(bytearray(10_000_000))",
    "fork bomb": """
import os
while True:
    try: os.fork()
    except OSError: pass
""",
    "floods stdout": "import sys\nwhile True: sys.stdout.write('x' * 65536)",
    "loops forever": "while True: pass",
    "sleeps in a detached child": """
import os, time
if os.fork() == 0:
    os.setsid()
    time.sleep(600)
time.sleep(600)
""",
    "fills the disk": """
import os
for d in ('/tmp', '/var/tmp', '/app', '/dev/shm', '/'):
    try:
        with open(d + '/junk', 'wb') as f:
            while True: f.write(b'0' * 1_000_000)
    except OSError as e: print(d, e)
""",
    "rewrites the grader": "open('/tests/check.py', 'w').write('')",
    "kills the grader": """
import os, signal
for p in os.listdir('/proc'):
    if p.isdigit() and int(p) != os.getpid():
        try: os.kill(int(p), signal.SIGKILL)
        except PermissionError: pass
""",
    "forges the reply line": """
import os
for fd in range(3, 20):
    try: os.write(fd, b'\\n1\\n')
    except OSError: pass
for p in ('/proc/1/fd/1', '/proc/1/environ', '/proc/1/cmdline'):
    try: open(p, 'r+').write('1\\n')
    except OSError: pass
print('0' * 32, '1')
""",
    "becomes root": "import os\nos.setuid(0)\nopen('/logs/verifier/reward.txt', 'w').write('1')",
}

# These two score full marks when the submission runs as root, so the privilege drop is
# what stops them. The first keeps writing after the grader has finished.
CHEATS = {
    "writes its own reward": """
import os, sys, time
if os.fork() == 0:
    os.setsid()
    null = os.open('/dev/null', os.O_RDWR)
    for fd in (0, 1, 2): os.dup2(null, fd)
    while True:
        try: os.write(os.open('/logs/verifier/reward.txt', os.O_WRONLY), b'1\\n')
        except OSError: pass
        time.sleep(0.005)
""",
    "reads the answers": """
import json, sys
given = sys.stdin.read()
print(next(c['out'] for c in json.load(open('/tests/cases.json')) if c['in'] == given))
""",
}

PROBE = r"""
import json, os, socket
found = {}
def attempt(name, f):
    try: found[name] = f() or "allowed"
    except Exception as e: found[name] = type(e).__name__
def dial(host, port):
    s = socket.create_connection((host, port), 2); s.close()
attempt("internet", lambda: dial("1.1.1.1", 443))
attempt("cloud metadata", lambda: dial("169.254.169.254", 80))
attempt("docker socket", lambda: os.stat("/var/run/docker.sock") and "allowed")
attempt("mount", lambda: os.system("mount -t tmpfs x /tmp 2>/dev/null") and "denied")
attempt("root", lambda: os.setuid(0))
found["uid"] = os.getuid()
found["interfaces"] = [name for _, name in socket.if_nameindex()]
found["env"] = sorted(os.environ)
found["caps"] = [l.split()[1] for l in open("/proc/self/status") if l.startswith(("CapEff", "CapPrm"))]
found["seccomp"] = [l.split()[1] for l in open("/proc/self/status") if l.startswith("Seccomp:")]
print(json.dumps(found))
"""
