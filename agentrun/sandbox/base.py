"""The sandbox interface: an isolated place where agent actions run.

Every action an agent takes (shell commands, file edits) happens INSIDE a
sandbox, never on the host. One sandbox per run, thrown away afterwards.

Backends:
  DockerSandbox -- real isolation (container, no network, resource limits). Use this.
  LocalSandbox  -- temp directory + subprocess. NOT isolated; for tests/dev only.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

MAX_OUTPUT_CHARS = 10_000  # keep agent observations small (LLM context is expensive)


@dataclass
class ExecResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out

    def as_observation(self) -> str:
        """Format the result as text an agent can read."""
        parts = [f"exit_code={self.exit_code}" + (" (TIMED OUT)" if self.timed_out else "")]
        if self.stdout:
            parts.append(f"stdout:\n{self.stdout}")
        if self.stderr:
            parts.append(f"stderr:\n{self.stderr}")
        return "\n".join(parts)


def truncate(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} chars truncated] ...\n{text[-half:]}"


class SandboxError(Exception):
    """The sandbox itself failed (not the agent's command). Worker will retry."""


class Sandbox(Protocol):
    async def start(self, repo_path: Path | None = None) -> None:
        """Create the sandbox and copy the task repo into its workspace."""

    async def exec(self, cmd: str, timeout_s: float = 60) -> ExecResult:
        """Run a shell command in the workspace."""

    async def write_file(self, path: str, content: str) -> None:
        """Write a file (path relative to the workspace)."""

    async def read_file(self, path: str) -> str:
        """Read a file (path relative to the workspace)."""

    async def stop(self) -> None:
        """Destroy the sandbox. Must be safe to call twice."""
