#!/bin/bash
cat > /app/solution.py <<'PY'
import sys
A = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
for line in sys.stdin:
    s = line.strip()
    if not s or any(c not in A for c in s):
        print("invalid")
        continue
    n = 0
    for c in s:
        n = n * 58 + A.index(c)
    zeros = len(s) - len(s.lstrip("1"))
    print("valid" if zeros + (n.bit_length() + 7) // 8 == 32 else "invalid")
PY
