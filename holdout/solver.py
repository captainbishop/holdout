"""Get answers to a task's steps.

Model calls happen on the worker, outside the sandbox, so the code being graded can't
reach the API key.
"""

from __future__ import annotations

import http.client
import json
import os
import random
import re
import threading
import urllib.error
import urllib.request

from .grade import Answer, NoAnswer, Solver, reference
from .tasks import Step, Task

FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.S | re.M)
NAMED = re.compile(r"^([^\n]+)\n+```[^\n]*\n(.*?)^```", re.S | re.M)
BUSY = {408, 409, 425, 429, 500, 502, 503, 504, 529}
PATIENCE = 600


def extract(reply: str, files: tuple[str, ...]) -> Answer:
    """Take each file's fenced block from a reply.

    With one file to find, that's the last block, or the whole reply if there is none.
    With several, each block's file is named on the line before it.
    """
    if len(files) == 1:
        blocks = FENCE.findall(reply)
        return {files[0]: blocks[-1] if blocks else reply}
    found = {name.strip(" \t`*#:"): text for name, text in NAMED.findall(reply)}
    return {name: found[name] for name in files if name in found}


def _request(step: Step) -> str:
    if len(step.submission) == 1:
        return f"{step.instruction}\nReply with the complete contents of `{step.submission[0]}` in one fenced code block."
    names = ", ".join(f"`{name}`" for name in step.submission)
    return (
        f"{step.instruction}\nReply with the complete contents of these files: {names}. Put each one in its own fenced "
        "code block, with its name alone on the line before the block."
    )


def _read(response: http.client.HTTPResponse, cancelled: threading.Event) -> tuple[str, str, dict]:
    """Put a streamed reply together. Return its text, the reason it ended and the tokens it used."""
    if "json" in response.headers.get("Content-Type", ""):
        # Some servers send the whole reply at once anyway.
        whole = json.load(response)
        choice = whole["choices"][0]
        return choice["message"]["content"] or "", choice.get("finish_reason") or "stop", whole.get("usage") or {}
    text, ended, usage = "", None, {}
    for line in response:
        if cancelled.is_set():
            raise RuntimeError("cancelled")
        if not line.startswith(b"data:"):
            continue
        if line[5:].strip() == b"[DONE]":
            return text, ended or "stop", usage
        event = json.loads(line[5:])
        if event.get("error"):
            raise RuntimeError(f"model API failed partway through: {str(event['error'])[:200]}")
        usage = event.get("usage") or usage
        for choice in event.get("choices") or []:
            text += (choice.get("delta") or {}).get("content") or ""
            ended = choice.get("finish_reason") or ended
    if ended is None:
        raise ConnectionError("it stopped partway through")
    return text, ended, usage


def call(url: str, key: str, body: dict, cancelled: threading.Event) -> tuple[str, str, dict]:
    """Ask a model API for a reply. When it's busy, wait and try again for up to ten minutes."""
    # Some APIs turn Python's own user agent away.
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}", "User-Agent": "holdout"}
    waited, tries = 0.0, 0
    while True:
        request, after = urllib.request.Request(url, json.dumps(body).encode(), headers), ""
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                return _read(response, cancelled)
        except urllib.error.HTTPError as err:
            said = err.read().decode(errors="replace")
            if "max_completion_tokens" in said and "max_tokens" in body:
                # OpenAI's newer models have their own name for the limit.
                body["max_completion_tokens"] = body.pop("max_tokens")
                continue
            problem = f"model API returned {err.code}: {said[:200]}"
            if err.code not in BUSY:
                raise RuntimeError(problem) from None
            after = err.headers.get("Retry-After", "")
        except (OSError, http.client.HTTPException) as err:
            problem = f"no complete reply from the model API: {err}"
        # Spread the retries out, so workers that were refused together don't return together.
        delay = float(after) if after.isdigit() else min(60, 2**tries) * random.uniform(0.5, 1)
        if waited + delay > PATIENCE:
            raise RuntimeError(problem)
        if cancelled.wait(delay):
            raise RuntimeError("cancelled")
        waited, tries = waited + delay, tries + 1


class Model:
    """Ask a model for each step in one conversation, so it sees the steps before it."""

    def __init__(self, options: dict, cancelled: threading.Event):
        self.messages, self.cancelled = [], cancelled
        # Tokens in and out so far, or None if the API doesn't count them.
        self.tokens: list[int] | None = None
        # Fireworks only sends a long reply as a stream.
        self.body = {**options, "messages": self.messages, "stream": True}
        del self.body["kind"]
        self.url = os.environ.get("HOLDOUT_MODEL_URL", "https://api.fireworks.ai/inference/v1").rstrip("/")
        self.key = os.environ.get("HOLDOUT_MODEL_KEY")
        if not self.key:
            raise RuntimeError("HOLDOUT_MODEL_KEY is not set on this worker")

    def __call__(self, step: Step, files: Answer) -> Answer:
        self.messages.append({"role": "user", "content": _request(step)})
        reply, ended, usage = call(f"{self.url}/chat/completions", self.key, self.body, self.cancelled)
        if "completion_tokens" in usage:
            before = self.tokens or [0, 0]
            self.tokens = [before[0] + usage.get("prompt_tokens", 0), before[1] + usage["completion_tokens"]]
        if ended == "length":
            raise NoAnswer("reply cut off at the token limit")
        self.messages.append({"role": "assistant", "content": reply})
        answer = extract(reply, step.submission)
        if not any(text.strip() for text in answer.values()):
            raise NoAnswer("no answer in the reply")
        return answer


def solver(task: Task, job: dict, cancelled: threading.Event) -> Solver:
    """Pick how a job gets its answers: a model, files already given, or the task's own solution."""
    kind = job["solver"]["kind"]
    if kind == "model":
        return Model(job["solver"], cancelled)
    if kind == "reference":
        return lambda step, files: reference(task, step, files)
    return lambda step, files: job["answers"][task.steps.index(step)]
