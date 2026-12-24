#!/bin/bash
cat > /app/client.py <<'PY'
import json
import os
import time
import urllib.error
import urllib.request

page, count, total = 1, 0, 0
while page:
    try:
        with urllib.request.urlopen(f"{os.environ['API_URL']}/payments?page={page}") as reply:
            body = json.load(reply)
    except urllib.error.HTTPError as err:
        if err.code != 503:
            raise
        time.sleep(int(err.headers["Retry-After"]))
        continue
    count += len(body["payments"])
    total += sum(payment["lamports"] for payment in body["payments"])
    page = body["next"]
print(count, total)
PY
