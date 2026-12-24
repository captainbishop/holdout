#!/bin/bash
cat > /app/solution.py <<'PY'
import sys
from decimal import Decimal, getcontext
getcontext().prec = 100
print(sum(int(Decimal(l.strip()).scaleb(9)) for l in sys.stdin if l.strip()))
PY
