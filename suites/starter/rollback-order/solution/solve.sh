#!/bin/bash
cat > /app/solution.py <<'PY'
import heapq
import sys
needs, blocked = {}, {}
for line in sys.stdin:
    if line.strip():
        a, b = line.split()
        needs.setdefault(a, set()).add(b)
        needs.setdefault(b, set())
for a in needs:
    blocked.setdefault(a, 0)
for deps in needs.values():
    for b in deps:
        blocked[b] += 1
ready = [a for a, n in blocked.items() if n == 0]
heapq.heapify(ready)
out = []
while ready:
    a = heapq.heappop(ready)
    out.append(a)
    for b in needs[a]:
        blocked[b] -= 1
        if blocked[b] == 0:
            heapq.heappush(ready, b)
print("\n".join(out) if len(out) == len(needs) else "cycle")
PY
