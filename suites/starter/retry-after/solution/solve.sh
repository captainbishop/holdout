#!/bin/bash
cat > /app/solution.py <<'PY'
import re
import sys
from datetime import datetime, timezone
lines = sys.stdin.read().split("\n")
if lines and lines[-1] == "":
    lines.pop()
now = int(lines[0])
for v in lines[1:]:
    v = v.strip()
    if re.fullmatch(r"[0-9]+", v):
        print(int(v))
        continue
    try:
        t = datetime.strptime(v, "%a, %d %b %Y %H:%M:%S GMT").replace(tzinfo=timezone.utc)
        print(max(0, int(t.timestamp()) - now))
    except ValueError:
        print("invalid")
PY
