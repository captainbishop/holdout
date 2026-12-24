from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.request


class ApiError(RuntimeError):
    pass


class Client:
    """Talk to one server, or to several that share a queue: `https://a:8700,https://b:8700`."""

    def __init__(self, url: str, token: str | None = None, ca: str | None = None):
        self.urls, self.token = [u.rstrip("/") for u in url.split(",")], token
        self.trust = ssl.create_default_context(cafile=ca or os.environ.get("HOLDOUT_CA"))

    def call(self, method: str, path: str, body: dict | None = None):
        """Try each server, starting with the one that answered last."""
        urls = self.urls
        for n, url in enumerate(urls):
            try:
                found = self._ask(url + path, method, body)
            except OSError as err:
                failed = err
                continue
            if n:
                self.urls = urls[n:] + urls[:n]
            return found
        raise failed

    def _ask(self, url: str, method: str, body: dict | None):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(url, data, headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30, context=self.trust) as response:
                return json.load(response)
        except urllib.error.HTTPError as err:
            message = f"{err.code}: {err.read().decode(errors='replace')[:300]}"
            if err.code == 503:
                raise OSError(message) from None
            raise ApiError(message) from None

    def get(self, path: str):
        return self.call("GET", path)

    def post(self, path: str, body: dict):
        return self.call("POST", path, body)

    def delete(self, path: str):
        return self.call("DELETE", path)
