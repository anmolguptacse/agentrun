"""AgentExecutor (M4): sandbox + CodeFixEnv + ClaudeAgent for one run."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from agentrun.agents.claude_agent import AgentConfig, ClaudeAgent
from agentrun.db.models import Run, Task
from agentrun.envs.code_fix import CodeFixEnv
from agentrun.sandbox import Sandbox
from agentrun.worker.executor import ExecutionResult, resolve_repo_path


class AgentExecutor:
    def __init__(
        self,
        sandbox_factory: Callable[[], Sandbox],
        tasks_dir: Path,
        client_factory: Callable[[], Any],
        config: AgentConfig | None = None,
        test_timeout_s: float = 120.0,
    ):
        self.sandbox_factory = sandbox_factory
        self.tasks_dir = tasks_dir
        self.client_factory = client_factory
        self.config = config or AgentConfig()
        self.test_timeout_s = test_timeout_s
        self._client = None

    @property
    def client(self) -> Any:
        # One client per worker process: shares the HTTP connection pool across runs.
        if self._client is None:
            self._client = self.client_factory()
        return self._client

    async def execute(self, run: Run, task: Task) -> ExecutionResult:
        env = CodeFixEnv(
            self.sandbox_factory(),
            instruction=task.instruction,
            repo_path=resolve_repo_path(task, self.tasks_dir),
            test_cmd=task.test_cmd,
            test_timeout_s=self.test_timeout_s,
        )
        agent = ClaudeAgent(self.client, model=run.model, config=self.config)
        try:
            episode = await agent.run_episode(env)
        finally:
            await env.close()  # sandbox destroyed even on timeout / cancel / error
        return agent.to_execution_result(episode)
