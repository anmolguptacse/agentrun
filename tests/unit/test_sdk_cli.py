"""SDK + CLI against a real in-process API with a live worker (fake executor).

TestClient runs the app (and our lifespan) in its own event loop, so the DB,
queue and worker are all created inside that lifespan.
"""

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import fakeredis
import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from agentrun.api.main import create_app
from agentrun.cli import main as cli
from agentrun.db.session import create_tables, make_engine, make_session_factory
from agentrun.jobqueue.redis_queue import RunQueue
from agentrun.sdk import AgentRunClient, AgentRunError
from agentrun.worker.executor import ExecutionResult, StepRecord
from agentrun.worker.runner import Worker

TASKS_DIR = Path(__file__).parents[2] / "tasks"


class SolvesEverything:
    """Fake executor: 'solves' tasks for model 'good', fails for others."""

    async def execute(self, run, task):
        await asyncio.sleep(0.02)
        solved = run.model == "good"
        return ExecutionResult(
            reward=1.0 if solved else 0.0,
            steps=[StepRecord({"tool": "run_shell", "command": "pytest -q"}, "1 passed")],
            tokens_in=100,
        )


@pytest.fixture
def api(tmp_path):
    @asynccontextmanager
    async def lifespan(app):
        engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'sdk.db'}")
        await create_tables(engine)
        sf = make_session_factory(engine)
        queue = RunQueue(fakeredis.FakeAsyncRedis())
        app.state.session_factory, app.state.queue = sf, queue
        worker = Worker(queue, sf, SolvesEverything(), concurrency=4, pop_timeout_s=0.05)
        stop = asyncio.Event()
        task = asyncio.create_task(worker.run_forever(stop))
        yield
        stop.set()
        await task
        await engine.dispose()

    with TestClient(create_app(lifespan=lifespan)) as tc:
        yield AgentRunClient(http=tc)


# ---------------------------------------------------------------------------- SDK
def test_sdk_task_registration_is_idempotent(api):
    first = api.register_tasks(TASKS_DIR)
    assert len(first) >= 10 and all(s == "created" for _, s in first)
    assert all(s == "exists" for _, s in api.register_tasks(TASKS_DIR))
    assert api.resolve_task_id("off_by_one") == api.resolve_task_id(
        next(t["id"] for t in api.list_tasks() if t["name"] == "off_by_one")
    )


def test_sdk_run_lifecycle(api):
    api.register_tasks(TASKS_DIR / "off_by_one")
    run = api.submit_run("off_by_one", model="good")
    done = api.wait_run(run["id"], timeout_s=10, poll_s=0.05)
    assert done["status"] == "succeeded" and done["reward"] == 1.0
    assert api.run_steps(run["id"])[0]["action_json"]["tool"] == "run_shell"


def test_sdk_errors(api):
    with pytest.raises(AgentRunError) as e:
        api.submit_run("no_such_task")
    assert e.value.status_code == 404
    with pytest.raises(AgentRunError) as e:
        api.get_run("nope")
    assert e.value.status_code == 404


def test_sdk_unreachable_api():
    with pytest.raises(AgentRunError, match="cannot reach"):
        AgentRunClient("http://127.0.0.1:1", timeout=1).health()


def test_sdk_eval(api):
    api.register_tasks(TASKS_DIR)
    ev = api.start_eval("e", models=["good", "bad"], tasks=["off_by_one", "word_freq"], k=2)
    assert ev["total_runs"] == 8
    report = api.wait_eval(ev["id"], timeout_s=20, poll_s=0.05)
    scores = {m["model"]: m["pass_at_1"] for m in report["models"]}
    assert scores == {"good": 1.0, "bad": 0.0}


# ---------------------------------------------------------------------------- CLI
@pytest.fixture
def run_cli(api, monkeypatch):
    monkeypatch.setattr(cli, "make_client", lambda _api: api)
    runner = CliRunner()

    def _run(*args):
        return runner.invoke(cli.app, list(args))

    return _run


def test_cli_task_add_and_list(run_cli):
    r = run_cli("task", "add", str(TASKS_DIR))
    assert r.exit_code == 0 and "created  off_by_one" in r.output
    r = run_cli("task", "list")
    assert "word_freq" in r.output


def test_cli_run_submit_wait_logs(run_cli):
    run_cli("task", "add", str(TASKS_DIR / "off_by_one"))
    r = run_cli("run", "submit", "off_by_one", "-m", "good", "--wait")
    assert r.exit_code == 0, r.output
    assert "succeeded" in r.output and "reward=1.0" in r.output
    run_id = r.output.split()[1]
    logs = run_cli("run", "logs", run_id)
    assert "run_shell(command='pytest -q')" in logs.output and "1 passed" in logs.output
    assert run_id in run_cli("run", "list").output


def test_cli_failed_run_exit_code(run_cli):
    run_cli("task", "add", str(TASKS_DIR / "off_by_one"))
    # model "bad" finishes (succeeded status) with reward 0 -> exit 0 means the run completed
    r = run_cli("run", "submit", "off_by_one", "-m", "bad", "--wait")
    assert r.exit_code == 0 and "reward=0.0" in r.output


def test_cli_eval_start_wait_and_report(run_cli):
    run_cli("task", "add", str(TASKS_DIR))
    r = run_cli("eval", "start", "--name", "nightly", "-m", "good", "-m", "bad",
                "-t", "off_by_one", "-t", "chunk_last", "-k", "2", "--wait")  # fmt: skip
    assert r.exit_code == 0, r.output
    assert "8 runs queued" in r.output and "pass@2" in r.output
    eval_id = r.output.split()[1].rstrip(":")
    report = json.loads(run_cli("eval", "report", eval_id, "--json").output)
    assert report["complete"] and len(report["tasks"]) == 4
    assert "nightly" in run_cli("eval", "list").output


def test_cli_api_error_is_clean(run_cli):
    r = run_cli("run", "show", "nope")
    assert r.exit_code != 0
    assert isinstance(r.exception, AgentRunError)  # main() turns this into "error: ..."
