"""Validate every benchmark task: the bug is real and the reference solution fixes it.

A broken task silently corrupts every eval that uses it: if the buggy repo already
passes, every model "solves" it; if the solution fails, no model can. So each
task must satisfy:  repo FAILS its tests  and  repo + solution PASSES them.
"""

import shutil
from pathlib import Path

import pytest

from agentrun.envs.code_fix import is_protected, is_test_file
from agentrun.sandbox.local_sandbox import LocalSandbox
from agentrun.tasks_loader import find_task_files, load_task_file

TASKS_DIR = Path(__file__).parents[2] / "tasks"
TASK_DIRS = [f.parent for f in find_task_files(TASKS_DIR)]


def test_benchmark_has_tasks():
    assert len(TASK_DIRS) >= 10


@pytest.mark.parametrize("task_dir", TASK_DIRS, ids=lambda d: d.name)
async def test_task_is_valid(task_dir: Path, tmp_path: Path):
    task = load_task_file(task_dir / "task.yaml")
    assert task.name == task_dir.name, "task name must match its directory"
    repo = TASKS_DIR / task.repo_path
    solution = task_dir / "solution"
    assert any(is_test_file(p.relative_to(repo)) for p in repo.rglob("*.py")), "no test files"
    assert solution.is_dir(), "every task needs a reference solution/"
    for f in solution.rglob("*"):
        assert not is_protected(f.relative_to(solution)), "solution must not change tests/config"

    sbx = LocalSandbox()
    await sbx.start(repo)
    try:
        assert not (await sbx.exec(task.test_cmd)).ok, "buggy repo already passes its tests"
    finally:
        await sbx.stop()

    fixed = tmp_path / "fixed"
    shutil.copytree(repo, fixed)
    shutil.copytree(solution, fixed, dirs_exist_ok=True)
    sbx = LocalSandbox()
    await sbx.start(fixed)
    try:
        res = await sbx.exec(task.test_cmd)
        assert res.ok, f"reference solution fails:\n{res.as_observation()}"
    finally:
        await sbx.stop()
