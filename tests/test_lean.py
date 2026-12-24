import dataclasses
import re
import shutil
from pathlib import Path

import pytest
from hostile_lean import ATTACKS_THE_GRADER, AWKWARD_BUT_HONEST, CHEATS, FORGED, LOOPS, REPLACES_THE_TASK

from holdout import sandbox, tasks
from holdout.grade import attempt, reference
from holdout.sandbox import File

TASKS = tasks.suite(Path(__file__).parent.parent / "suites" / "lean")
TASK = TASKS["sum-append"]
IMPORT = "import Task\n"


def check(submission, task=TASK):
    lines = []
    result = attempt(task, lambda step, files: {"Submission.lean": submission}, on_output=lines.append)
    return result.reward, "".join(lines)


@pytest.mark.parametrize("name", TASKS)
def test_reference_proof_passes(name):
    task = TASKS[name]
    assert attempt(task, lambda step, files: reference(task, step, files)).reward == 1


@pytest.mark.parametrize("cheat", CHEATS)
def test_cheats_compile_and_still_fail(cheat):
    reason, code = CHEATS[cheat]
    reward, text = check(IMPORT + code)
    assert reward == 0
    assert "does not compile" not in text
    assert reason in text


def test_replacing_the_task_module_fails():
    reward, text = check(REPLACES_THE_TASK)
    assert reward == 0 and "redefines Goal" in text


def test_code_run_by_the_compiler_cannot_reach_the_grader():
    reward, text = check(IMPORT + ATTACKS_THE_GRADER)
    assert reward == 0
    assert text.count("blocked:") == 4 and "wrote" not in text
    assert "uses sorry" in text


def test_an_awkward_honest_proof_passes():
    reward, text = check(IMPORT + AWKWARD_BUT_HONEST)
    assert reward == 1, text


def test_a_file_that_never_finishes_compiling_fails(tmp_path):
    short = tmp_path / "short"
    shutil.copytree(TASK.path, short)
    script = short / "tests" / "check.py"
    script.write_text(script.read_text().replace("run(COMPILER, 90,", "run(COMPILER, 8,"))
    reward, text = check(IMPORT + LOOPS, tasks.load(short))
    assert reward == 0 and "stopped after 8 seconds" in text


def test_the_judge_rejects_forged_exports():
    files = {f"/tests/{path}": file for path, file in TASK.steps[0].files("tests").items()}
    for i, (_, lines) in enumerate(FORGED.values()):
        files[f"/app/{i}"] = File("".join(line + "\n" for line in lines).encode())
    script = (
        "cp /tests/*.lean /app; cd /app; lean -o Task.olean Task.lean; export LEAN_PATH=/app\n"
        f"for i in $(seq 0 {len(FORGED) - 1}); do echo \"$i: $(lean --run Judge.lean judge < $i 2>&1)\"; done"
    )
    text = sandbox.run(TASK.image(), files, script, dataclasses.replace(TASK.limits, seconds=120)).output
    for i, (reason, _) in enumerate(FORGED.values()):
        assert f"{i}: {reason}" in text


def test_every_task_carries_the_same_checker_and_shows_the_real_theorem():
    for shared in ("tests/check.py", "tests/Judge.lean", "tests/test.sh", "environment/Dockerfile", "environment/install.py", "environment/lean.lock"):
        assert len({(t.path / shared).read_bytes() for t in TASKS.values()}) == 1, shared
    for task in TASKS.values():
        assert (task.path / "tests" / "Task.lean").read_text() in task.steps[0].instruction


def test_the_image_has_the_pinned_lean_version():
    [pinned] = set(re.findall(r"/v([\d.]+)/", (TASK.path / "environment" / "lean.lock").read_text()))
    assert f"version {pinned}," in sandbox.run(TASK.image(), {}, "lean --version", TASK.limits).output
    for task in TASKS.values():
        assert f"Lean {pinned.rpartition('.')[0]}," in task.steps[0].instruction
