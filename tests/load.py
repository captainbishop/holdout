"""Find how many running jobs a server can keep up with.

    python tests/load.py                                    one server on SQLite
    python tests/load.py --db postgresql://... --servers 2  two servers on Postgres

Each simulated job prints all the time, so it renews four times a second. That's the most
a worker ever sends. The server keeps up if 95% of renewals are answered within a quarter
of a second. The simulated workers run on the same machine and compete with the server
for its processors, so a server with a machine to itself does better.
"""

import argparse
import multiprocessing
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

from holdout.client import Client

PROCESSES = 8


def jobs(url, count, seconds, results):
    """Hold `count` jobs, renewing each one four times a second."""
    client, times, failed = Client(url, "load"), [], []

    def hold(delay):
        job = client.post("/claim", {"worker": "load", "suite": "load"})
        end = time.monotonic() + seconds
        due = time.monotonic() + delay
        while due < end:
            time.sleep(max(0, due - time.monotonic()))
            began = time.monotonic()
            try:
                if not client.post(f"/jobs/{job['id']}/renew", {"token": job["token"], "text": "a line of output\n"}):
                    failed.append("lease lost")
            except (RuntimeError, OSError) as err:
                failed.append(str(err))
            times.append(time.monotonic() - began)
            due = max(due + 0.25, time.monotonic())
        client.post(f"/jobs/{job['id']}/finish", {"token": job["token"], "reward": 1, "reason": "", "seconds": 1, "answers": []})

    threads = [threading.Thread(target=hold, args=(0.25 * n / count,)) for n in range(count)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    results.put((times, failed))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db")
    parser.add_argument("--servers", type=int, default=1)
    parser.add_argument("--seconds", type=float, default=8)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        env = {**os.environ, "HOLDOUT_TOKEN": "load", "HOLDOUT_DB": args.db or f"{folder}/load.db"}
        command = [sys.executable, "-m", "holdout", "serve", "--port", "0"]
        servers = [subprocess.Popen(command, env=env, stdout=subprocess.PIPE, text=True) for _ in range(args.servers)]
        urls = [re.search(r"http://\S+", server.stdout.readline())[0] for server in servers]
        try:
            print("jobs  renewals a second  95% answered within")
            for count in (40, 80, 160, 240, 320, 480, 640):
                Client(urls[0], "load").post("/runs", {
                    "name": "load", "suite": "load", "tasks": [f"t{n}" for n in range(count)], "attempts": 1, "solver": {"kind": "reference"}})
                results = multiprocessing.Queue()
                workers = [
                    multiprocessing.Process(target=jobs, args=(urls[n % len(urls)], count // PROCESSES, args.seconds, results))
                    for n in range(PROCESSES)]
                [w.start() for w in workers]
                got = [results.get() for _ in workers]
                [w.join() for w in workers]
                times, failed = sorted(t for g in got for t in g[0]), [f for g in got for f in g[1]]
                slowest = times[int(len(times) * 0.95)]
                print(f"{count:4}  {len(times) / args.seconds:18.0f}  {slowest * 1000:16.0f} ms" + (f"  {len(failed)} failed: {failed[0]}" if failed else ""))
                if slowest > 0.25 or failed:
                    break
        finally:
            for server in servers:
                server.terminate()


if __name__ == "__main__":
    main()
