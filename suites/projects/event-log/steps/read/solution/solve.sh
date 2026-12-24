#!/bin/bash
cat > /app/events.py <<'PY'
def read(lines):
    for line in lines:
        fields = line.split()
        if len(fields) != 3:
            continue
        try:
            yield int(fields[0]), fields[1], int(fields[2])
        except ValueError:
            continue
PY
