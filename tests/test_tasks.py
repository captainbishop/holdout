from pathlib import Path

import pytest

from holdout import sandbox, tasks
from holdout.sandbox import File, Limits

SUITES = Path(__file__).parent.parent / "suites"
TOML = """
[metadata]
submission = "answer.py"

[verifier]
timeout_sec = 90

[environment]
cpus = 1
memory_mb = 512
storage_mb = 128
"""


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "a-task"
    for name, text in {
        "task.toml": TOML, "instruction.md": "Print 1.\n", "tests/test.sh": "true\n", "environment/Dockerfile": "NOT A DOCKERFILE\n",
    }.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def test_a_task_is_read_from_its_folder(folder):
    task = tasks.suite(folder.parent)["a-task"]
    [step] = task.steps
    assert (step.name, step.instruction, step.submission, step.seconds) == ("", "Print 1.\n", ("answer.py",), 90)
    assert step.files("tests") == {"test.sh": File(b"true\n")}
    assert task.limits == Limits(seconds=90, memory_mb=512, cpus=1, scratch_mb=128)
    assert task.hosts == ()


def test_steps_share_tests_and_add_their_own():
    task = tasks.load(SUITES / "projects" / "event-log")
    assert [step.name for step in task.steps] == ["read", "total", "since"]
    assert [step.submission for step in task.steps] == [("events.py",), ("totals.py",), ("totals.py",)]
    assert [step.min_reward for step in task.steps] == [1, 0, 0]
    assert task.steps[0].files("tests").keys() == {"test.sh", "runner.py", "check.py"}
    assert task.steps[0].files("tests")["check.py"] != task.steps[1].files("tests")["check.py"]


@pytest.mark.parametrize("old,new,problem", [
    ('"answer.py"', '""', "`submission`"),
    ('"answer.py"', '"/etc/passwd"', "`submission`"),
    ('"answer.py"', '["a.py", "../b.py"]', "`submission`"),
    ("memory_mb = 512", "memory_mb = 0", "`memory_mb` must be a number above zero"),
    ("cpus = 1", "cpus = -1", "`cpus` must be"),
    ("storage_mb = 128", 'storage_mb = "128"', "`storage_mb` must be"),
    ("timeout_sec = 90", "timeout_sec = nan", "`timeout_sec` must be"),
    ("cpus = 1", 'docker_image = "--privileged"', "isn't the name of an image"),
    ("storage_mb = 128", 'storage_mb = 128\n[[steps]]\nname = "../../other"', "a step can't be named"),
    ("storage_mb = 128", 'storage_mb = 128\n[[steps]]\nname = ""', "a step can't be named"),
    ("cpus = 1", "gpus = 1", r"doesn't support `gpus` under \[environment\]"),
    ("timeout_sec = 90", "environment_mode = 'separate'", r"doesn't support `environment_mode` under \[verifier\]"),
    ("cpus = 1", 'os = "windows"', "Linux"),
    ("cpus = 1", 'env = {KEY = "${HOLDOUT_MODEL_KEY}"}', "`KEY` copies a variable from the worker"),
    ("cpus = 1", 'network_mode = "public"', "allowlist"),
    ("cpus = 1", "allow_internet = true", "allowlist"),
    ("cpus = 1", 'network_mode = "allowlist"', "allowed_hosts"),
    ("cpus = 1", 'network_mode = "allowlist"\nallowed_hosts = ["https://a.com/x"]', "isn't a host name"),
])
def test_what_cannot_be_honoured_is_refused(folder, old, new, problem):
    (folder / "task.toml").write_text(TOML.replace(old, new))
    with pytest.raises(ValueError, match=f"a-task: .*{problem}"):
        tasks.load(folder)


def test_a_link_out_of_the_task_is_refused(folder):
    (folder / "tests" / "secret").symlink_to("/etc/passwd")
    with pytest.raises(ValueError, match="tests/secret links to a file outside the task"):
        tasks.load(folder)


def test_any_change_gives_the_suite_a_new_digest(folder):
    before = tasks.digest(folder.parent)
    (folder / "tests" / "test.sh").write_text("false\n")
    assert tasks.digest(folder.parent) != before


@pytest.mark.parametrize("step,image", [("build", ""), ("pull", 'docker_image = "holdout-no-such-image:0"\n')])
def test_an_image_docker_cannot_make_is_reported(folder, step, image):
    (folder / "task.toml").write_text(TOML + image)
    with pytest.raises(RuntimeError, match=f"docker {step} failed"):
        tasks.load(folder).image()


@pytest.mark.parametrize("old,new,problem", [
    ("", "", "isn't on this machine"),
    ("memory_mb = 512", "memory_mb = 900_000_000", "asks for more"),
    ("timeout_sec = 90", "timeout_sec = 90_000", "asks for more"),
    ("cpus = 1", 'cpus = 1\nnetwork_mode = "allowlist"\nallowed_hosts = ["example.com"]', "needs a network"),
])
def test_an_untrusted_task_stays_inside_the_sandbox(folder, monkeypatch, old, new, problem):
    (folder / "task.toml").write_text(TOML.replace(old, new))
    monkeypatch.setattr(sandbox, "has", lambda image: problem != "isn't on this machine")
    with pytest.raises(SystemExit, match=problem):
        tasks.confine({"a-task": tasks.load(folder)}, slots=1)


def test_an_untrusted_task_runs_only_while_its_image_is_here(folder, monkeypatch):
    monkeypatch.setattr(sandbox, "has", lambda image: True)
    task = tasks.confine({"a-task": tasks.load(folder)}, slots=1)["a-task"]
    monkeypatch.undo()
    # The Dockerfile here is broken, so an attempt to build it would raise.
    assert not sandbox.has(task.image())
