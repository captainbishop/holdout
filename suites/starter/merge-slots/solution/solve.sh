#!/bin/bash
cat > /app/solution.py <<'PY'
import sys
rows = sorted(tuple(map(int, l.split())) for l in sys.stdin if l.strip())
out = []
for s, e in rows:
    if out and s <= out[-1][1] + 1:
        out[-1][1] = max(out[-1][1], e)
    else:
        out.append([s, e])
for s, e in out:
    print(s, e)
PY
