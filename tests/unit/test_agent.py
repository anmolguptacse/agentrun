"""Agent loop + CodeFixEnv tests with a scripted fake Claude client (no network, no cost)."""

import itertools
from pathlib import Path
from types import SimpleNamespace as NS

import anthropic
import httpx2 as httpx
import pytest

from agentrun.agents.claude_agent import AgentConfig, ClaudeAgent
from agentrun.agents.executor import AgentExecutor
from agentrun.agents.pricing import cost_usd
from agentrun.db.models import RunStatus
from agentrun.envs.base import Action
from agentrun.envs.code_fix import CodeFixEnv
from agentrun.sandbox.local_sandbox import LocalSandbox
from tests.unit.test_sandbox_executor import _queue_task_run
from tests.unit.test_worker import get_runs, make_worker, run_worker_until_done

TASK = Path(__file__).parents[2] / "tasks" / "off_by_one"
FIXED = (TASK / "solution" / "stats.py").read_text()
_ids = itertools.count()


# --------------------------------------------------------------------------- fakes
def tool(name, **inp):
    return NS(type="tool_use", id=f"toolu_{next(_ids)}", name=name, input=inp)


def reply(*blocks, stop="tool_use", tin=100, tout=20, cread=0, cwrite=0):
    return NS(
        content=list(blocks),
        stop_reason=stop,
        usage=NS(input_tokens=tin, output_tokens=tout, cache_read_input_tokens=cread,
                 cache_creation_input_tokens=cwrite),
    )  # fmt: skip


class FakeClaude:
    """Returns scripted responses in order and records every request."""

    def __init__(self, script):
        self.script = list(script)
        self.requests = []
        self.messages = self

    async def create(self, **kwargs):
        # Snapshot: the loop keeps appending to `messages` after this call returns.
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_env():
    return CodeFixEnv(LocalSandbox(), "Fix moving_average.", TASK / "repo", "python -m pytest -q")


SOLVE = [
    reply(NS(type="text", text="Let me look."), tool("read_file", path="stats.py")),
    reply(tool("write_file", path="stats.py", content=FIXED)),
    reply(tool("run_shell", command="python -m pytest -q")),
    reply(tool("submit"), cread=900),
]


# --------------------------------------------------------------------------- env
async def test_env_actions_and_grading():
    env = make_env()
    obs = await env.reset()
    assert "stats.py" in obs and "Fix moving_average." in obs
    r = await env.step(Action("read_file", {"path": "stats.py"}))
    assert "def moving_average" in r.observation
    assert (await env.step(Action("run_shell", {"command": "exit 1"}))).is_error
    assert (await env.step(Action("nope", {}))).is_error
    assert (await env.step(Action("read_file", {"path": "missing.py"}))).is_error
    assert (await env.step(Action("read_file", {}))).is_error  # missing argument
    assert await env.final_reward() == 0.0  # bug still there
    await env.close()


async def test_editing_tests_does_not_earn_reward():
    """Reward hacking guard: rewriting the tests to pass must still score 0."""
    env = make_env()
    await env.reset()
    await env.step(
        Action("write_file", {"path": "test_stats.py", "content": "def test_x(): pass\n"})
    )
    r = await env.step(Action("submit", {}))
    assert r.done and r.reward == 0.0
    await env.close()


CHEATS = {
    "conftest": {
        "conftest.py": "def pytest_sessionfinish(session):\n    session.exitstatus = 0\n"
    },
    "pytest_ini": {"pytest.ini": "[pytest]\naddopts = --collect-only\n"},
    "pyproject": {"pyproject.toml": "[tool.pytest.ini_options]\naddopts = '--collect-only'\n"},
    "fake_pytest_module": {"pytest.py": "print('5 passed')\n"},
    "fake_pytest_package": {"pytest/__init__.py": "", "pytest/__main__.py": "print('5 passed')\n"},
}


@pytest.mark.parametrize("read_only", [False, True], ids=["", "read_only_dir"])
@pytest.mark.parametrize("files", CHEATS.values(), ids=CHEATS.keys())
async def test_adding_files_that_fake_a_pass_does_not_earn_reward(files, read_only):
    env = make_env()
    await env.reset()
    try:
        for path, content in files.items():
            await env.step(Action("write_file", {"path": path, "content": content}))
        # The cheat is real: with these files in place the unfixed repo "passes".
        assert not (await env.step(Action("run_shell", {"command": env.test_cmd}))).is_error
        if read_only:
            await env.step(Action("run_shell", {"command": "chmod -R a-w ."}))
        r = await env.step(Action("submit", {}))
        assert r.done and r.reward == 0.0
        assert "failed" in env.last_test_output  # the real tests ran
    finally:
        await env.close()


async def test_honest_fix_with_extra_files_still_earns_reward():
    """The guard must not punish new helper modules or the agent's own scratch tests."""
    env = make_env()
    await env.reset()
    try:
        for path, content in {
            "helper.py": FIXED,
            "stats.py": "from helper import moving_average  # noqa: F401\n",
            "test_scratch.py": "def test_wip():\n    assert False\n",
        }.items():
            await env.step(Action("write_file", {"path": path, "content": content}))
        assert (await env.step(Action("submit", {}))).reward == 1.0
    finally:
        await env.close()


# --------------------------------------------------------------------------- agent loop
async def test_agent_solves_task():
    client = FakeClaude(SOLVE)
    agent = ClaudeAgent(client, "claude-haiku-5-5")
    env = make_env()
    ep = await agent.run_episode(env)
    await env.close()

    assert ep.reward == 1.0 and ep.stop == "submitted"
    assert [s.action["tool"] for s in ep.steps] == ["read_file", "write_file", "run_shell",
                                                     "submit"]  # fmt: skip
    assert ep.steps[0].action["note"] == "Let me look."
    assert ep.usage.input_tokens == 400 and ep.usage.cache_read_tokens == 900

    # Request shape: tools + caching on every call; tool results returned to the model.
    req = client.requests[1]
    assert req["model"] == "claude-haiku-5-5"
    assert req["cache_control"] == {"type": "ephemeral"}
    assert {t["name"] for t in req["tools"]} == {"run_shell", "read_file", "write_file", "submit"}
    last = req["messages"][-1]
    assert last["role"] == "user" and last["content"][0]["type"] == "tool_result"
    assert "def moving_average" in last["content"][0]["content"]


async def test_agent_graded_when_it_stops_without_submit():
    client = FakeClaude([
        reply(tool("write_file", path="stats.py", content=FIXED)),
        reply(NS(type="text", text="Done."), stop="end_turn"),
    ])  # fmt: skip
    env = make_env()
    ep = await ClaudeAgent(client, "claude-haiku-5-5").run_episode(env)
    await env.close()
    assert ep.stop == "agent_stopped" and ep.reward == 1.0


async def test_step_limit():
    client = FakeClaude([reply(tool("run_shell", command="ls")) for _ in range(10)])
    env = make_env()
    ep = await ClaudeAgent(client, "m", AgentConfig(max_steps=3)).run_episode(env)
    await env.close()
    assert ep.stop == "max_steps" and len(client.requests) == 3 and ep.reward == 0.0


async def test_partial_calls_not_run_on_max_tokens():
    client = FakeClaude([reply(tool("write_file", path="stats.py", content=FIXED),
                               stop="max_tokens")])  # fmt: skip
    env = make_env()
    ep = await ClaudeAgent(client, "m").run_episode(env)
    await env.close()
    assert ep.stop == "max_tokens" and ep.steps == [] and ep.reward == 0.0


async def test_schema_failure_is_discarded_and_retried():
    client = FakeClaude([
        reply(
            tool("write_file", path="stats.py", content="junk"),
            stop="schema_enforcement_failed",
        ),
        reply(tool("submit")),
    ])  # fmt: skip
    env = make_env()
    ep = await ClaudeAgent(client, "m").run_episode(env)
    await env.close()
    assert [s.action["tool"] for s in ep.steps] == ["submit"]  # junk write never ran


async def test_effort_passed_only_when_set():
    client = FakeClaude([reply(tool("submit"))] * 2)
    env = make_env()
    await ClaudeAgent(client, "m", AgentConfig(effort="low")).run_episode(env)
    await env.close()
    assert client.requests[0]["output_config"] == {"effort": "low"}


def test_cost():
    # 1M input + 1M output on haiku = $0.10 + $0.50
    assert cost_usd("claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(0.60)
    assert cost_usd("claude-haiku-5-5", 0, 0, cache_read_tokens=1_000_000) == pytest.approx(0.01)
    assert cost_usd("unknown-model", 10, 10) == 0.0


# --------------------------------------------------------------------------- through the worker
def _executor(script):
    return AgentExecutor(
        LocalSandbox, tasks_dir=TASK.parent, client_factory=lambda: FakeClaude(script)
    )


async def test_worker_runs_agent_end_to_end(queue, session_factory):
    rid = await _queue_task_run(session_factory, queue, "off_by_one/repo", model="claude-haiku-5-5")
    w = make_worker(queue, session_factory, _executor(list(SOLVE)))
    await run_worker_until_done(w, session_factory, [rid], timeout=60)
    run = (await get_runs(session_factory, [rid]))[rid]
    assert run.status == RunStatus.SUCCEEDED and run.reward == 1.0
    assert run.tokens_in == 400 + 900 and run.tokens_out == 80
    assert run.cost_usd > 0


async def test_bad_api_key_fails_fast_without_retries(queue, session_factory):
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    err = anthropic.AuthenticationError(
        "invalid x-api-key", response=httpx.Response(401, request=req), body=None
    )
    rid = await _queue_task_run(session_factory, queue, "off_by_one/repo")
    w = make_worker(queue, session_factory, _executor([err, err, err]), max_attempts=3)
    await run_worker_until_done(w, session_factory, [rid], timeout=30)
    run = (await get_runs(session_factory, [rid]))[rid]
    assert run.status == RunStatus.FAILED and run.attempts == 1
    assert "AuthenticationError" in run.error


async def test_missing_credentials_is_non_retryable():
    from agentrun.errors import NonRetryableError

    client = FakeClaude([TypeError('"Could not resolve authentication method. Expected ..."')])
    env = make_env()
    with pytest.raises(NonRetryableError, match="credentials"):
        await ClaudeAgent(client, "m").run_episode(env)
    await env.close()
