"""Executors do the actual work of a run.

The worker doesn't care HOW a run is executed; it just calls `execute()`.
- FakeExecutor (now): sleeps and returns a random reward. It lets us build and
  load-test the scheduling machinery without Docker or LLM costs.
- SandboxTestExecutor (M3): runs the task's tests inside a sandbox.
- AgentExecutor (M4): starts a sandbox + environment and runs a Claude agent.
"""

import asyncio
import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from agentrun.config import Settings
from agentrun.db.models import Run, Task
from agentrun.sandbox import Sandbox, make_sandbox


@dataclass
class StepRecord:
    action: dict
    observation: str = ""
    duration_ms: int = 0


@dataclass
class ExecutionResult:
    reward: float
    steps: list[StepRecord] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


class Executor(Protocol):
    async def execute(self, run: Run, task: Task) -> ExecutionResult: ...


class FakeExecutor:
    """Pretends to be an agent. Tunable so tests can simulate slowness and flakiness."""

    def __init__(
        self,
        min_s: float = 0.05,
        max_s: float = 0.2,
        success_rate: float = 0.7,
        crash_rate: float = 0.0,
        seed: int | None = None,
    ):
        self.min_s, self.max_s = min_s, max_s
        self.success_rate = success_rate
        self.crash_rate = crash_rate
        self.rng = random.Random(seed)

    async def execute(self, run: Run, task: Task) -> ExecutionResult:
        await asyncio.sleep(self.rng.uniform(self.min_s, self.max_s))
        if self.rng.random() < self.crash_rate:
            raise RuntimeError("simulated infrastructure crash")
        solved = self.rng.random() < self.success_rate
        steps = [
            StepRecord({"tool": "run_shell", "cmd": "ls"}, "src/ tests/"),
            StepRecord({"tool": "write_file", "path": "src/main.py"}, "ok"),
            StepRecord({"tool": "submit"}, "tests passed" if solved else "tests failed"),
        ]
        return ExecutionResult(
            reward=1.0 if solved else 0.0, steps=steps, tokens_in=1200, tokens_out=300
        )


def resolve_repo_path(task: Task, tasks_dir: Path) -> Path | None:
    """Relative task.repo_path values live under the tasks directory."""
    if not task.repo_path:
        return None
    p = Path(task.repo_path)
    return p if p.is_absolute() else tasks_dir / p


class SandboxTestExecutor:
    """M3: copy the task repo into a fresh sandbox and run its tests. No agent yet.

    reward = 1.0 if `test_cmd` passes, else 0.0. This proves the sandbox
    pipeline end to end; M4 puts an agent loop between "start" and "test".
    """

    def __init__(
        self, sandbox_factory: Callable[[], Sandbox], tasks_dir: Path, test_timeout_s: float = 120.0
    ):
        self.sandbox_factory = sandbox_factory
        self.tasks_dir = tasks_dir
        self.test_timeout_s = test_timeout_s

    async def execute(self, run: Run, task: Task) -> ExecutionResult:
        sandbox = self.sandbox_factory()
        try:
            await sandbox.start(
                resolve_repo_path(task, self.tasks_dir)
            )  # SandboxError -> worker retries
            t0 = time.monotonic()
            res = await sandbox.exec(task.test_cmd, timeout_s=self.test_timeout_s)
            step = StepRecord(
                action={"tool": "run_tests", "cmd": task.test_cmd},
                observation=res.as_observation(),
                duration_ms=int((time.monotonic() - t0) * 1000),
            )
            return ExecutionResult(reward=1.0 if res.ok else 0.0, steps=[step])
        finally:
            await sandbox.stop()  # always destroy the sandbox, even on timeout/cancel


def _sandbox_factory(settings: Settings) -> Callable[[], Sandbox]:
    opts = {}
    if settings.sandbox_backend == "docker":
        opts = {
            "image": settings.sandbox_image,
            "mem_limit": settings.sandbox_mem_limit,
            "cpus": settings.sandbox_cpus,
        }
    return lambda: make_sandbox(settings.sandbox_backend, **opts)


def build_executor(settings: Settings) -> Executor:
    if settings.executor == "fake":
        return FakeExecutor(min_s=settings.fake_min_s, max_s=settings.fake_max_s)
    if settings.executor == "sandbox":
        return SandboxTestExecutor(
            _sandbox_factory(settings),
            tasks_dir=Path(settings.tasks_dir),
            test_timeout_s=settings.test_timeout_s,
        )
    if settings.executor == "agent":
        import anthropic  # lazy: only agent workers need the SDK and credentials

        from agentrun.agents.claude_agent import AgentConfig
        from agentrun.agents.executor import AgentExecutor

        return AgentExecutor(
            _sandbox_factory(settings),
            tasks_dir=Path(settings.tasks_dir),
            client_factory=anthropic.AsyncAnthropic,  # reads ANTHROPIC_API_KEY / ant login
            config=AgentConfig(max_steps=settings.agent_max_steps, effort=settings.agent_effort),
            test_timeout_s=settings.test_timeout_s,
        )
    raise ValueError(f"unknown executor '{settings.executor}' (fake | sandbox | agent)")
