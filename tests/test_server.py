import socket
import threading

import pytest

from holdout import server
from holdout.client import ApiError, Client
from holdout.store import Store

RUN = {"name": "r", "suite": "s", "tasks": ["a"], "attempts": 1, "solver": {"kind": "reference"}}


@pytest.fixture
def start(tmp_path):
    """Start servers that share one queue, and return their addresses."""
    store, running = Store(str(tmp_path / "s.db")), []

    def run():
        web = server.make(store, "127.0.0.1", 0, "secret")
        threading.Thread(target=web.serve_forever, daemon=True).start()
        running.append(web)
        return f"http://127.0.0.1:{web.server_port}"

    yield run
    for web in running:
        web.shutdown()
        web.server_close()
    store.close()


@pytest.mark.parametrize("token", [None, "", "wrong"])
def test_requests_need_a_token(start, token):
    client = Client(start(), token)
    for request in (lambda: client.get("/runs"), lambda: client.post("/runs", {**RUN, "name": "x" * 300_000})):
        with pytest.raises(ApiError, match="401"):
            request()


def test_a_stranger_cannot_make_the_server_read_forever(start):
    with socket.create_connection(("127.0.0.1", int(start().rsplit(":", 1)[1])), timeout=10) as stranger:
        stranger.sendall(b"POST /claim HTTP/1.1\r\nContent-Length: -1\r\n\r\n")
        assert b" 401 " in stranger.recv(1000)


def test_other_machines_need_a_token(tmp_path):
    with pytest.raises(SystemExit, match="HOLDOUT_TOKEN"):
        server.make(Store(str(tmp_path / "s.db")), "0.0.0.0", 0, None)


def test_a_job_goes_from_the_queue_to_a_result(start):
    client = Client(start(), "secret")
    run = client.post("/runs", RUN)["id"]
    job = client.post("/claim", {"worker": "w", "suite": "s"})
    held, answers = {"token": job["token"]}, [{"a.py": "print(1)"}]
    assert client.post(f"/jobs/{job['id']}/renew", {**held, "text": "hello\n"})
    assert client.post(f"/jobs/{job['id']}/finish", {**held, "reward": 1, "reason": "passed", "seconds": 2, "answers": answers})
    [done] = client.get(f"/runs/{run}")["jobs"]
    assert (done["state"], done["reward"]) == ("done", 1)
    assert [line["text"] for line in client.get(f"/runs/{run}/logs")] == ["hello\n"]
    assert client.get(f"/runs/{run}/answers/a/0") == answers


@pytest.mark.parametrize("change", [
    {"tasks": []}, {"tasks": ["a", "a"]}, {"attempts": 0}, {"solver": {"kind": "guess"}}, {"solver": {"kind": "given"}}, {"id": "../x"},
])
def test_a_bad_run_is_refused(start, change):
    with pytest.raises(ApiError, match="400"):
        Client(start(), "secret").post("/runs", {**RUN, **change})
