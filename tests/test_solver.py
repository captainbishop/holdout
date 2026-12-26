import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from model_api import serve, stream

from holdout import solver, tasks
from holdout.grade import attempt

SUITES = Path(__file__).parent.parent / "suites"
TASK = tasks.load(SUITES / "starter" / "merge-slots")
STEPS = tasks.load(SUITES / "projects" / "event-log")
SPLIT = tasks.load(SUITES / "projects" / "split-bill")


@pytest.fixture
def model(monkeypatch):
    replies = []
    with serve(lambda: replies.pop(0)) as (url, requests):
        monkeypatch.setenv("HOLDOUT_MODEL_URL", url)
        monkeypatch.setenv("HOLDOUT_MODEL_KEY", "k")
        yield SimpleNamespace(replies=replies, requests=requests)


class Never(threading.Event):
    """A run nobody cancels. It records each wait instead of waiting."""

    def __init__(self):
        super().__init__()
        self.waits = []

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return False


def ask(task, cancelled=None):
    return solver.solver(task, {"solver": {"kind": "model", "model": "m", "max_tokens": 9000}}, cancelled or Never())


@pytest.mark.parametrize("reply,code", [
    ("Here:\n```python\nprint(1)\n```\nDone.", "print(1)\n"),
    ("```\ndraft\n```\nBetter:\n```py\nfinal\n```", "final\n"),
    ("print(2)", "print(2)"),
])
def test_one_file_is_the_last_block(reply, code):
    assert solver.extract(reply, ("a.py",)) == {"a.py": code}


def test_several_files_are_told_apart_by_the_line_before_each_block():
    reply = "Two files.\n\n`bill/a.py`\n```python\nA = 1\n```\n\n**b.py**:\n\n```\nB = 2\n```\nnotes.md\n```\nextra\n```\n"
    assert solver.extract(reply, ("bill/a.py", "b.py")) == {"bill/a.py": "A = 1\n", "b.py": "B = 2\n"}
    assert solver.extract("I can't do that.", ("bill/a.py", "b.py")) == {}


def test_a_model_is_given_the_task_and_the_key(model):
    model.replies[:] = [(200, {}, stream("```python\nprint(3)\n```"))]
    assert ask(TASK)(TASK.steps[0], {}) == {"solution.py": "print(3)\n"}
    [request] = model.requests
    assert (request["path"], request["auth"]) == ("/v1/chat/completions", "Bearer k")
    assert request.keys() == {"path", "auth", "model", "max_tokens", "messages", "stream"}
    assert TASK.steps[0].instruction in request["messages"][0]["content"]


def test_later_steps_continue_the_conversation(model):
    model.replies[:] = [(200, {}, stream(f"```python\nstep = {n}\n```")) for n in (1, 2)]
    answer = ask(STEPS)
    assert answer(STEPS.steps[0], {}) == {"events.py": "step = 1\n"}
    assert answer(STEPS.steps[1], {}) == {"totals.py": "step = 2\n"}
    assert [message["role"] for message in model.requests[1]["messages"]] == ["user", "assistant", "user"]
    assert "step = 1" in model.requests[1]["messages"][1]["content"]
    assert answer.tokens == [8, 10]


def test_a_server_that_does_not_stream_still_works(model):
    whole = {"choices": [{"message": {"content": "print(5)"}, "finish_reason": "stop"}]}
    used = {"usage": {"prompt_tokens": 7, "completion_tokens": 2}}
    model.replies[:] = [(200, {"Content-Type": "application/json"}, json.dumps(reply)) for reply in (whole, whole | used)]
    answer = ask(TASK)
    for tokens in (None, [7, 2]):
        assert answer(TASK.steps[0], {}) == {"solution.py": "print(5)"}
        assert answer.tokens == tokens


def test_a_reply_cut_off_at_the_limit_scores_zero_and_says_why(model):
    model.replies[:] = [(200, {}, stream("```python\nprint(6)", ended="length"))]
    answer = ask(TASK)
    grade = attempt(TASK, answer)
    assert (grade.reward, grade.reason) == (0, "reply cut off at the token limit")
    assert answer.tokens == [4, 5]


@pytest.mark.parametrize("task,reply", [(TASK, " "), (TASK, "```python\n```"), (SPLIT, "I can't do that.")])
def test_a_reply_with_no_answer_scores_zero_and_says_why(model, task, reply):
    model.replies[:] = [(200, {}, stream(reply))]
    grade = attempt(task, ask(task))
    assert (grade.reward, grade.reason) == (0, "no answer in the reply")


def test_an_api_with_its_own_name_for_the_limit_is_asked_again(model):
    refusal = "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."
    model.replies[:] = [(400, {}, refusal), (200, {}, stream("print(7)"))]
    assert ask(TASK)(TASK.steps[0], {}) == {"solution.py": "print(7)"}
    assert "max_tokens" not in model.requests[1] and model.requests[1]["max_completion_tokens"] == 9000


def test_a_busy_api_is_asked_again(model):
    half = stream("print(4)").split("data: {\"choices\": [{\"delta\": {}")[0]
    model.replies[:] = [(429, {"Retry-After": "7"}, ""), (503, {}, ""), (200, {}, half), (200, {}, stream("print(4)"))]
    never = Never()
    assert ask(TASK, never)(TASK.steps[0], {}) == {"solution.py": "print(4)"}
    first, second, third = never.waits
    assert first == 7 and 1 <= second <= 2 and 2 <= third <= 4


def test_an_api_that_stays_busy_is_a_fault(model):
    model.replies[:] = [(503, {}, "")] * 50
    never = Never()
    with pytest.raises(RuntimeError, match="returned 503"):
        ask(TASK, never)(TASK.steps[0], {})
    assert 540 < sum(never.waits) <= solver.PATIENCE


def test_a_bad_request_is_not_repeated(model):
    model.replies[:] = [(400, {}, "")]
    never = Never()
    with pytest.raises(RuntimeError, match="returned 400"):
        ask(TASK, never)(TASK.steps[0], {})
    assert never.waits == []


@pytest.mark.parametrize("reply", [(429, {"Retry-After": "500"}, ""), (200, {}, stream("one two three"))])
def test_a_cancelled_run_stops_asking(model, reply):
    model.replies[:] = [reply]
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(RuntimeError, match="cancelled"):
        ask(TASK, cancelled)(TASK.steps[0], {})


def test_a_missing_key_is_a_fault_not_a_score(monkeypatch):
    monkeypatch.delenv("HOLDOUT_MODEL_KEY", raising=False)
    with pytest.raises(RuntimeError, match="HOLDOUT_MODEL_KEY"):
        ask(TASK)
