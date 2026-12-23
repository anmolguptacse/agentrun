"""Executors do the actual work of a run.

The worker doesn't care HOW a run is executed; it just calls `execute()`.
- FakeExecutor (now): sleeps and returns a random reward. It lets us build and
  load-test the scheduling machinery without Docker or LLM costs.
- AgentExecutor (M4): starts a sandbox + environment and runs a Claude agent.
"""

import asyncio
import random
from dataclasses import dataclass, field
from typing import Protocol

from agentrun.db.models import Run, Task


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


def build_executor(name: str) -> Executor:
    if name == "fake":
        return FakeExecutor()
    raise ValueError(f"unknown executor '{name}' (available: fake)")
