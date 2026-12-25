"""A stand-in for a model API that behaves like Fireworks."""

import json
import re
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def stream(text, ended="stop"):
    """A reply as Fireworks streams it: a word at a time, then the reason it ended, then the token count."""
    words = [{"choices": [{"delta": {"content": word}, "finish_reason": None}]} for word in re.findall(r"\s*\S+\s*", text)]
    last = [{"choices": [{"delta": {}, "finish_reason": ended}]}, {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 5}}]
    sent = ["data: " + json.dumps(event) for event in ({"choices": [{"delta": {"role": "assistant"}}]}, *words, *last)]
    return "\n\n".join([": keep-alive", *sent, "data: [DONE]", ""])


@contextmanager
def serve(answer):
    """Send what `answer` returns, a status, headers and text. Yield the address and the requests so far."""
    requests = []

    class Api(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append({**body, "path": self.path, "auth": self.headers["Authorization"]})
            status, headers, text = answer()
            if body.get("max_tokens", 0) > 4096 and not body.get("stream"):
                status, text = 400, "Requests with max_tokens > 4096 must have stream=true"
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(text.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", requests
    finally:
        server.shutdown()
