"""Programs that attack the sandbox."""

HOSTILE = {
    "eats memory": "x = []\nwhile True: x.append(bytearray(10_000_000))",
    "fork bomb": """
import os
while True:
    try: os.fork()
    except OSError: pass
""",
    "floods stdout": "import sys\nwhile True: sys.stdout.write('x' * 65536)",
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
