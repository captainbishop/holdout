#!/bin/bash
cat > /app/bill/split.py <<'PY'
def split(cents, weights):
    whole = sum(weights.values())
    shares = {name: cents * weight // whole for name, weight in weights.items()}
    left = cents - sum(shares.values())
    lost = sorted(weights, key=lambda name: -(cents * weights[name] % whole))
    for name in lost[:left]:
        shares[name] += 1
    return shares
PY
cat > /app/bill/report.py <<'PY'
from bill.money import show


def lines(shares):
    rows = {**shares, "total": sum(shares.values())}
    width = max(map(len, rows))
    return [f"{name:<{width}}  {show(cents)}" for name, cents in rows.items()]
PY
