#!/bin/bash
cat > /app/solution.py <<'PY'
import sys
from collections import defaultdict, deque
first, *rest = [l for l in sys.stdin if l.strip()]
limit, window = map(int, first.split())
seen = defaultdict(deque)
for line in rest:
    t, key = line.split()
    t = int(t)
    q = seen[key]
    while q and q[0] <= t - window:
        q.popleft()
    if len(q) < limit:
        q.append(t)
        print("allow")
    else:
        print("deny")
PY
