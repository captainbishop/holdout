#!/bin/bash
cat > /app/totals.py <<'PY'
import argparse
import sys
from collections import Counter

from events import read

parser = argparse.ArgumentParser()
parser.add_argument("--since", type=int)
since = parser.parse_args().since
totals = Counter()
for time, kind, amount in read(sys.stdin):
    if since is None or time >= since:
        totals[kind] += amount
for kind in sorted(totals):
    print(kind, totals[kind])
PY
