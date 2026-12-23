"""The M3 pipeline: worker -> sandbox -> run task tests -> reward. Uses LocalSandbox."""

import shutil
from pathlib import Path

from sqlalchemy import select

from agentrun.db.models import Run, RunStatus, Step, Task
from agentrun.sandbox import SandboxError
from agentrun.sandbox.local_sandbox import LocalSandbox
from agentrun.tasks_loader import find_task_files, load_task_file
from agentrun.worker.executor import SandboxTestExecutor
from tests.unit.test_worker import get_runs, make_worker, run_worker_until_done

TASKS_DIR = Path(__file__).parents[2] / "tasks"


async def _queue_task_run(
    sf, queue, repo_path, test_cmd="python -m pytest -q", model="none"
) -> str:
    async with sf() as s:
        task = Task(name="t", instruction="fix", repo_path=str(repo_path), test_cmd=test_cmd)
        s.add(task)
        await s.flush()
        run = Run(task_id=task.id, model=model)
        s.add(run)
        await s.commit()
    await queue.enqueue(run.id)
    return run.id


def _executor(tasks_dir=TASKS_DIR):
    return SandboxTestExecutor(LocalSandbox, tasks_dir=tasks_dir, test_timeout_s=60)


def test_task_yaml_loads():
    files = find_task_files(TASKS_DIR)
    assert TASKS_DIR / "off_by_one" / "task.yaml" in files
    task = load_task_file(TASKS_DIR / "off_by_one" / "task.yaml")
    assert task.name == "off_by_one" and task.repo_path == "off_by_one/repo"


async def test_buggy_repo_gets_reward_0(queue, session_factory):
    rid = await _queue_task_run(session_factory, queue, "off_by_one/repo")
    await run_worker_until_done(
        make_worker(queue, session_factory, _executor()), session_factory, [rid], timeout=60
    )
    run = (await get_runs(session_factory, [rid]))[rid]
    assert run.status == RunStatus.SUCCEEDED
    assert run.reward == 0.0
    async with session_factory() as s:
        step = (await s.scalars(select(Step).where(Step.run_id == rid))).one()
    assert step.action_json["tool"] == "run_tests"
    assert "failed" in step.observation_text


async def test_fixed_repo_gets_reward_1(queue, session_factory, tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(TASKS_DIR / "off_by_one" / "repo", repo)
    shutil.copy(TASKS_DIR / "off_by_one" / "solution" / "stats.py", repo / "stats.py")
    rid = await _queue_task_run(session_factory, queue, repo)  # absolute path
    await run_worker_until_done(
        make_worker(queue, session_factory, _executor()), session_factory, [rid], timeout=60
    )
    assert (await get_runs(session_factory, [rid]))[rid].reward == 1.0


async def test_sandbox_failure_is_retried_then_fails(queue, session_factory):
    rid = await _queue_task_run(session_factory, queue, "does/not/exist")
    w = make_worker(queue, session_factory, _executor(), max_attempts=2)
    await run_worker_until_done(w, session_factory, [rid], timeout=30)
    run = (await get_runs(session_factory, [rid]))[rid]
    assert run.status == RunStatus.FAILED and run.attempts == 2
    assert SandboxError.__name__ in run.error


async def test_sandbox_always_cleaned_up(queue, session_factory):
    created: list[LocalSandbox] = []

    def factory():
        s = LocalSandbox()
        created.append(s)
        return s

    rid = await _queue_task_run(session_factory, queue, "off_by_one/repo")
    ex = SandboxTestExecutor(factory, tasks_dir=TASKS_DIR)
    await run_worker_until_done(
        make_worker(queue, session_factory, ex), session_factory, [rid], timeout=60
    )
    assert len(created) == 1 and created[0].workdir is None
