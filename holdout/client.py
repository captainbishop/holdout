from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.request


class ApiError(RuntimeError):
    pass


class Client:
    def __init__(self, url: str, token: str | None = None, ca: str | None = None):
        self.url, self.token = url.rstrip("/"), token
        self.trust = ssl.create_default_context(cafile=ca or os.environ.get("HOLDOUT_CA"))

    def call(self, method: str, path: str, body: dict | None = None):
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data, headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30, context=self.trust) as response:
                return json.load(response)
        except urllib.error.HTTPError as err:
            raise ApiError(f"{err.code}: {err.read().decode(errors='replace')[:300]}") from None

    def get(self, path: str):
        return self.call("GET", path)

    def post(self, path: str, body: dict):
        return self.call("POST", path, body)

    def delete(self, path: str):
        return self.call("DELETE", path)
