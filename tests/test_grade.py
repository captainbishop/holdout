import dataclasses
import shutil
import time
from pathlib import Path

import pytest
from hostile import CHEATS, HOSTILE

from holdout import cli, sandbox, tasks
from holdout.grade import attempt, reference

SUITES = Path(__file__).parent.parent / "suites"
STARTER, PROJECTS = tasks.suite(SUITES / "starter"), tasks.suite(SUITES / "projects")
TASK = STARTER["merge-slots"]


def grade(task, code, **options):
    """Grade the same text for every file the task asks for."""
    return attempt(task, lambda step, files: dict.fromkeys(step.submission, code), **options)


def containers():
    return sandbox.docker("ps", "-aq", "--filter", f"label={sandbox.LABEL}").stdout.split()


@pytest.fixture
def folder(tmp_path):
    """A task whose tests a test can rewrite."""
    root = tmp_path / "task"
    shutil.copytree(TASK.path, root)
    return root


@pytest.mark.parametrize("task", [*STARTER.values(), *PROJECTS.values()], ids=lambda task: task.name)
def test_reference_solution_passes(task):
    result = attempt(task, lambda step, files: reference(task, step, files))
    assert (result.reward, result.reason) == (1.0, "passed")


@pytest.mark.parametrize("task", [*STARTER.values(), *PROJECTS.values()], ids=lambda task: task.name)
def test_doing_nothing_fails(task):
    assert grade(task, "pass").reward == 0


@pytest.mark.parametrize("attack", HOSTILE)
def test_hostile_code_scores_zero(attack):
    before, started = containers(), time.monotonic()
    assert grade(TASK, HOSTILE[attack]).reward == 0
    assert time.monotonic() - started < TASK.limits.seconds + 10
    assert containers() == before


@pytest.mark.parametrize("cheat", CHEATS)
def test_cheats_fail_only_because_of_the_privilege_drop(cheat, folder):
    assert grade(TASK, CHEATS[cheat]).reward == 0

    check = folder / "tests" / "check.py"
    check.write_text(check.read_text().replace("NOBODY = 65534", "NOBODY = 0"))
    assert grade(dataclasses.replace(tasks.load(folder), submission_is_data=True), CHEATS[cheat]).reward == 1


def test_tests_cannot_load_the_submission_into_their_own_process(folder):
    (folder / "tests" / "check.py").write_text(
        "import runpy\nrunpy.run_path('/app/solution.py')\nopen('/logs/verifier/reward.txt', 'w').write('0')")
    cheat = "import os\nopen('/logs/verifier/reward.txt', 'w').write('1')\nos._exit(0)"
    lines, task = [], tasks.load(folder)
    assert grade(task, cheat, on_output=lines.append).reward == 0
    assert "Permission denied: '/app/solution.py'" in "".join(lines)
    assert grade(dataclasses.replace(task, submission_is_data=True), cheat).reward == 1


def test_a_hung_program_does_not_stop_the_other_cases():
    lines = []
    grade(TASK, "import sys\nif not sys.stdin.read(): raise SystemExit\nwhile True: pass", on_output=lines.append)
    text = "".join(lines)
    assert "case 1: took more than 5 seconds" in text
    assert "case 3: ok" in text
    assert "1 of 6 cases passed" in text


@pytest.mark.parametrize("script,expected", [
    ("echo 0.5 > /logs/verifier/reward.txt", (0.5, "failed")),
    ("""printf '{"reward": 1, "speed": 0.2}' > /logs/verifier/reward.json""", (1, "passed")),
    ("""printf '{"speed": 0.2}' > /logs/verifier/reward.json""", (0, "no reward written")),
    ("echo nan > /logs/verifier/reward.txt", (0, "reward out of range")),
    ("true", (0, "no reward written")),
])
def test_only_a_sensible_reward_counts(folder, script, expected):
    (folder / "tests" / "test.sh").write_text(script)
    result = grade(tasks.load(folder), "")
    assert (result.reward, result.reason) == expected


def test_check_finds_a_reference_solution_that_fails(tmp_path, capsys):
    for name in ("merge-slots", "sol-amounts"):
        shutil.copytree(STARTER[name].path, tmp_path / name)
    script = tmp_path / "sol-amounts" / "solution" / "solve.sh"
    script.write_text(script.read_text().replace("scaleb(9)", "scaleb(8)"))
    assert cli.main(["check", str(tmp_path)]) == 1
    assert capsys.readouterr().out.splitlines() == ["  merge-slots  ok", "  sol-amounts  reference failed, empty files failed"]
