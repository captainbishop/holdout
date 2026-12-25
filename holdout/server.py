"""An HTTP API for the queue."""

from __future__ import annotations

import hmac
import json
import logging
import re
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .store import Store

MAX_BODY = 16_000_000
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
NAME = re.compile(r"[\w.-]{1,64}")
log = logging.getLogger("holdout")


def _create(store: Store, body: dict) -> dict:
    tasks, attempts, solver = body["tasks"], body["attempts"], body["solver"]
    if not isinstance(tasks, list) or not tasks or len(set(tasks)) != len(tasks):
        raise ValueError("tasks must be a list of unique names")
    if not isinstance(attempts, int) or not 1 <= attempts <= 1000:
        raise ValueError("attempts must be from 1 to 1000")
    if solver.get("kind") not in ("reference", "given", "model"):
        raise ValueError("unknown solver")
    given, run = body.get("answers"), body.get("id")
    if solver["kind"] == "given" and (not given or any(not given.get(t) for t in tasks)):
        raise ValueError("every task needs an answer")
    if run is not None and not re.fullmatch(r"\w{1,64}", run):
        raise ValueError("a run id is made of letters and digits")
    return {"id": store.create(str(body["name"]), body["suite"], tasks, attempts, solver, given, run)}


def _add_worker(store: Store, body: dict) -> dict:
    if not NAME.fullmatch(body["name"]):
        raise ValueError("a worker's name is made of letters, digits, dots and dashes")
    return {"token": store.add_worker(body["name"])}


def routes(store: Store) -> tuple[list, list]:
    """Return what a worker may do, and what only the owner may do."""
    def run(m, q, b):
        found = store.run(m[1])
        return (200, found) if found else (404, {"error": "no such run"})

    worker = [
        ("GET", r"/pending/(\w+)", lambda m, q, b: (200, store.pending(m[1]))),
        ("POST", r"/claim", lambda m, q, b: (200, store.claim(b["worker"], b["suite"]))),
        ("POST", r"/jobs/(\d+)/renew", lambda m, q, b: (200, store.renew(int(m[1]), b["token"], b.get("text", "")))),
        ("POST", r"/jobs/(\d+)/finish", lambda m, q, b: (200, store.finish(
            int(m[1]), b["token"], float(b["reward"]), b["reason"], float(b["seconds"]), b["answers"], b.get("tokens")))),
        ("POST", r"/jobs/(\d+)/fail", lambda m, q, b: (200, store.fail(int(m[1]), b["token"], b["reason"]))),
    ]
    owner = [
        ("GET", r"/runs", lambda m, q, b: (200, store.runs())),
        ("POST", r"/runs", lambda m, q, b: (201, _create(store, b))),
        ("GET", r"/runs/(\w+)", run),
        ("POST", r"/runs/(\w+)/cancel", lambda m, q, b: (200, store.cancel(m[1]))),
        ("GET", r"/runs/(\w+)/logs", lambda m, q, b: (200, store.logs(m[1], int(q.get("after", ["0"])[0])))),
        ("GET", r"/runs/(\w+)/answers/([\w.-]+)/(\d+)", lambda m, q, b: (200, store.answers(m[1], m[2], int(m[3])))),
        ("GET", r"/workers", lambda m, q, b: (200, store.workers())),
        ("POST", r"/workers", lambda m, q, b: (201, _add_worker(store, b))),
        ("DELETE", r"/workers/([\w.-]+)", lambda m, q, b: (200, store.remove_worker(m[1]))),
    ]
    return worker, owner


def make(
    store: Store, host: str, port: int, token: str | None,
    *, cert: str | None = None, key: str | None = None, plain_http: bool = False,
) -> ThreadingHTTPServer:
    if host not in LOOPBACK and not token:
        raise SystemExit("Set HOLDOUT_TOKEN before listening on an address other machines can reach.")
    if host not in LOOPBACK and not cert and not plain_http:
        raise SystemExit("Other machines need HTTPS: pass --cert and --key, or --plain-http on a network you trust.")
    for_worker, for_owner = ([(method, re.compile(path + r"\Z"), handler) for method, path, handler in table] for table in routes(store))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 60

        def handle_any(self) -> None:
            url = urlsplit(self.path)
            given = self.headers.get("Authorization", "").removeprefix("Bearer ")
            owner = not token or hmac.compare_digest(given.encode(), token.encode())
            try:
                length = max(0, int(self.headers.get("Content-Length") or 0))
                known = owner or (given and store.knows(given))
                if not known or length > MAX_BODY:
                    # Take in a little, or the client sees a dropped connection and not the reply.
                    self.rfile.read(min(length, 65536))
                    return self.reply(*((413, {"error": "too large"}) if known else (401, {"error": "bad token"})), close=True)
                raw = self.rfile.read(length)
                for method, path, handler in for_worker + for_owner:
                    if method == self.command and (match := path.match(url.path)):
                        if not owner and (method, path, handler) not in for_worker:
                            return self.reply(403, {"error": "a worker's token can't do this"})
                        return self.reply(*handler(match, parse_qs(url.query), json.loads(raw or b"{}")))
                self.reply(404, {"error": "not found"})
            except (KeyError, TypeError, ValueError, AttributeError) as err:
                self.reply(400, {"error": f"{type(err).__name__}: {err}"})
            except OSError:
                self.close_connection = True
            except Exception as err:
                # The database is the only other thing that can fail, and it may come back.
                log.warning("%s %s: %s", self.command, url.path, err)
                self.reply(503, {"error": "the queue is unavailable"})

        do_GET = do_POST = do_DELETE = handle_any

        def reply(self, status: int, body: object, close: bool = False) -> None:
            data = json.dumps(body).encode()
            self.close_connection = self.close_connection or close
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            if close:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args) -> None:
            pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 128

        def handle_error(self, request, address) -> None:
            log.debug("connection from %s failed", address, exc_info=True)

    server = Server((host, port), Handler)
    if cert:
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.load_cert_chain(cert, key)
        # Shake hands in the thread that serves the connection, so a slow client can't
        # hold up the others.
        server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    return server
