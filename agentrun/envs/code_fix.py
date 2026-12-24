"""CodeFixEnv: "here is a repo with a bug; make the tests pass".

Actions: run_shell, read_file, write_file, submit.
Reward:  1.0 if the task's tests pass at grading time, else 0.0.

Reward-hacking guard: before grading, every file that can steer the test run
(tests, conftest.py, pytest config, modules shadowing pytest, cached bytecode) is
deleted and the originals are copied back. Editing the tests, or ADDING something
like a conftest.py that forces a pass, earns nothing.

Not covered: the code under test runs in the same process as the tests, so source
code written to subvert the process (e.g. os._exit(0) on import) can still fake a pass.
"""

import shlex
import time
from pathlib import Path

from agentrun.envs.base import Action, Env, StepResult
from agentrun.sandbox import Sandbox

SHELL_TIMEOUT_S = 60

# Files that configure pytest or run before it, wherever they are in the repo.
RUNNER_FILES = {
    "conftest.py", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg",
    "pytest.py", "_pytest.py", "pluggy.py", "sitecustomize.py", "usercustomize.py",
}  # fmt: skip
# `python -m pytest` puts the repo first on sys.path, so these would replace the real ones.
RUNNER_DIRS = {"pytest", "_pytest", "pluggy"}


def is_test_file(rel: Path) -> bool:
    return (
        rel.name.startswith("test_")
        or rel.name.endswith("_test.py")
        or rel.name == "conftest.py"
        or "tests" in rel.parts
    )


def is_protected(rel: Path) -> bool:
    """Files the agent can't change for grading: the tests and whatever controls their run."""
    return is_test_file(rel) or rel.name in RUNNER_FILES or not RUNNER_DIRS.isdisjoint(rel.parts)


def _remove_protected_cmd() -> str:
    """Shell command deleting everything `is_protected` matches, plus cached bytecode."""

    def names(patterns) -> str:
        return " -o ".join(f"-name {shlex.quote(p)}" for p in sorted(patterns))

    files = names(RUNNER_FILES | {"test_*", "*_test.py"})
    dirs = names(RUNNER_DIRS | {"tests", "__pycache__"})
    # chmod first: a read-only directory must not protect a planted file.
    return (
        "chmod -R u+rwX . && "
        f"find . \\( \\( ! -type d \\( {files} \\) \\) -o \\( {dirs} \\) \\) "
        "-prune -exec rm -rf -- {} +"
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
            if not await self._restore_protected_files():
                self.last_test_output = "Could not restore the original test files."
                self._reward = 0.0
                return self._reward
            t0 = time.monotonic()
            res = await self.sandbox.exec(self.test_cmd, timeout_s=self.test_timeout_s)
            self.grade_ms = int((time.monotonic() - t0) * 1000)
            self.last_test_output = res.as_observation()
            self._reward = 1.0 if res.ok else 0.0
        return self._reward

    async def close(self) -> None:
        await self.sandbox.stop()

    # ------------------------------------------------------------------ helpers
    async def _restore_protected_files(self) -> bool:
        """Put tests and test config back to their original state. False = agent prevented it."""
        if self.repo_path is None:
            return True
        cleanup = await self.sandbox.exec(_remove_protected_cmd(), timeout_s=SHELL_TIMEOUT_S)
        if not cleanup.ok:
            return False
        for f in sorted(self.repo_path.rglob("*")):
            rel = f.relative_to(self.repo_path)
            if f.is_file() and is_protected(rel) and "__pycache__" not in rel.parts:
                await self.sandbox.write_file(str(rel), f.read_text())
        return True
