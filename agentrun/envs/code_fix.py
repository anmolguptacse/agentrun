"""CodeFixEnv: "here is a repo with a bug; make the tests pass".

Actions: run_shell, read_file, write_file, submit.
Reward:  1.0 if the task's tests pass at grading time, else 0.0.

Reward-hacking guard: before grading, every original test file is copied
back into the sandbox. An agent that "fixes" the bug by editing or deleting
the tests gets reward 0.
"""

import time
from pathlib import Path

from agentrun.envs.base import Action, Env, StepResult
from agentrun.sandbox import Sandbox

SHELL_TIMEOUT_S = 60


def is_test_file(rel: Path) -> bool:
    return (
        rel.name.startswith("test_")
        or rel.name.endswith("_test.py")
        or rel.name == "conftest.py"
        or "tests" in rel.parts
    )


class CodeFixEnv(Env):
    def __init__(
        self,
        sandbox: Sandbox,
        instruction: str,
        repo_path: Path | None,
        test_cmd: str,
        test_timeout_s: float = 120,
    ):
        self.sandbox = sandbox
        self.instruction = instruction
        self.repo_path = Path(repo_path) if repo_path else None
        self.test_cmd = test_cmd
        self.test_timeout_s = test_timeout_s
        self.submitted = False
        self._reward: float | None = None
        self.last_test_output = ""

    # ------------------------------------------------------------------ episode
    async def reset(self) -> str:
        await self.sandbox.start(self.repo_path)
        listing = await self.sandbox.exec("find . -type f -not -path '*/.*' | sort | head -200")
        return (
            f"{self.instruction.strip()}\n\n"
            f"Repository files (working directory is the repo root):\n{listing.stdout}\n"
            f"Tests are run with: {self.test_cmd}\n"
            "When you are done, call the `submit` tool."
        )

    async def step(self, action: Action) -> StepResult:
        if self.submitted:
            return StepResult("Episode already finished.", done=True, is_error=True)
        try:
            if action.tool == "run_shell":
                res = await self.sandbox.exec(
                    str(action.args["command"]), timeout_s=SHELL_TIMEOUT_S
                )
                return StepResult(res.as_observation(), is_error=not res.ok)
            if action.tool == "read_file":
                return StepResult(await self.sandbox.read_file(str(action.args["path"])))
            if action.tool == "write_file":
                path, content = str(action.args["path"]), str(action.args["content"])
                await self.sandbox.write_file(path, content)
                return StepResult(f"Wrote {len(content)} chars to {path}.")
            if action.tool == "submit":
                self.submitted = True
                reward = await self.final_reward()
                verdict = "All tests pass." if reward == 1.0 else "Tests still fail."
                return StepResult(f"Submitted. {verdict}", reward=reward, done=True)
            return StepResult(f"Unknown tool '{action.tool}'.", is_error=True)
        except KeyError as e:
            return StepResult(f"Missing argument {e} for {action.tool}.", is_error=True)
        except (FileNotFoundError, PermissionError) as e:
            return StepResult(f"{type(e).__name__}: {e}", is_error=True)

    async def final_reward(self) -> float:
        if self._reward is None:
            await self._restore_test_files()
            t0 = time.monotonic()
            res = await self.sandbox.exec(self.test_cmd, timeout_s=self.test_timeout_s)
            self.grade_ms = int((time.monotonic() - t0) * 1000)
            self.last_test_output = res.as_observation()
            self._reward = 1.0 if res.ok else 0.0
        return self._reward

    async def close(self) -> None:
        await self.sandbox.stop()

    # ------------------------------------------------------------------ helpers
    async def _restore_test_files(self) -> None:
        if self.repo_path is None:
            return
        for f in sorted(self.repo_path.rglob("*")):
            rel = f.relative_to(self.repo_path)
            if f.is_file() and is_test_file(rel):
                await self.sandbox.write_file(str(rel), f.read_text())
