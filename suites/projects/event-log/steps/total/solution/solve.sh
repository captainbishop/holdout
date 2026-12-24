#!/bin/bash
cat > /app/totals.py <<'PY'
import sys
from collections import Counter

from events import read

totals = Counter()
for _, kind, amount in read(sys.stdin):
    totals[kind] += amount
for kind in sorted(totals):
    print(kind, totals[kind])
PY
