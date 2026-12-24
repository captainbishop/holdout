import socket
import subprocess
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

    def run(**options):
        web = server.make(store, "127.0.0.1", 0, "secret", **options)
        threading.Thread(target=web.serve_forever, daemon=True).start()
        running.append(web)
        return f"{'https' if options.get('cert') else 'http'}://127.0.0.1:{web.server_port}"

    yield run
    for web in running:
        web.shutdown()
        web.server_close()
    store.close()


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    folder = tmp_path_factory.mktemp("tls")
    cert, key = str(folder / "cert.pem"), str(folder / "key.pem")
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "2",
         "-subj", "/CN=holdout", "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", key, "-out", cert],
        check=True, capture_output=True)
    return cert, key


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


def test_a_workers_token_only_lets_it_work(start):
    url = start()
    owner = Client(url, "secret")
    run = owner.post("/runs", RUN)["id"]
    worker = Client(url, owner.post("/workers", {"name": "lagos-1"})["token"])
    job = worker.post("/claim", {"worker": "w", "suite": "s"})
    assert worker.post(f"/jobs/{job['id']}/renew", {"token": job["token"]})
    for forbidden in ("/runs", f"/runs/{run}", f"/runs/{run}/logs", f"/runs/{run}/answers/a/0", "/workers"):
        with pytest.raises(ApiError, match="403"):
            worker.get(forbidden)
    with pytest.raises(ApiError, match="403"):
        worker.post("/runs", RUN)

    assert owner.delete("/workers/lagos-1")
    with pytest.raises(ApiError, match="401"):
        worker.post("/claim", {"worker": "w", "suite": "s"})


@pytest.mark.parametrize("options,problem", [
    ({"token": None}, "HOLDOUT_TOKEN"), ({"token": "secret"}, "HTTPS"), ({"token": None, "plain_http": True}, "HOLDOUT_TOKEN"),
])
def test_other_machines_need_a_token_and_https(tmp_path, options, problem):
    with pytest.raises(SystemExit, match=problem):
        server.make(Store(str(tmp_path / "s.db")), "0.0.0.0", 0, **options)


def test_https_works_and_the_certificate_is_checked(start, certificate):
    cert, key = certificate
    url = start(cert=cert, key=key)
    assert Client(url, "secret", ca=cert).get("/runs") == []
    with pytest.raises(OSError, match="CERTIFICATE_VERIFY_FAILED"):
        Client(url, "secret").get("/runs")
    with pytest.raises(OSError):
        Client(url.replace("https", "http"), "secret").get("/runs")


def test_a_silent_connection_does_not_block_the_others(start, certificate):
    url = start(cert=certificate[0], key=certificate[1])
    silent = [socket.create_connection(("127.0.0.1", int(url.rsplit(":", 1)[1]))) for _ in range(3)]
    assert Client(url, "secret", ca=certificate[0]).get("/runs") == []
    for connection in silent:
        connection.close()


def test_a_client_moves_on_when_a_server_is_down(start):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        down = f"http://127.0.0.1:{unused.getsockname()[1]}"
    up = start()
    client = Client(f"{down},{up}", "secret")
    assert client.get("/runs") == []
    assert client.urls == [up, down]
    with pytest.raises(OSError):
        Client(f"{down},{down}", "secret").get("/runs")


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
