"""LocalSandbox: runs commands in a temporary directory on the host.

WARNING: this is NOT a security boundary. A command can still read/write
anything your user can. It exists so the full pipeline can be developed and
tested on machines without Docker. Use DockerSandbox for real agents.
"""

import asyncio
import os
import shutil
import signal
import sys
import tempfile
from pathlib import Path

from agentrun.sandbox.base import ExecResult, SandboxError, truncate


class LocalSandbox:
    def __init__(self) -> None:
        self.workdir: Path | None = None

    async def start(self, repo_path: Path | None = None) -> None:
        self.workdir = Path(tempfile.mkdtemp(prefix="agentrun-sbx-"))
        try:
            if repo_path is not None:
                if not Path(repo_path).is_dir():
                    raise SandboxError(f"task repo not found: {repo_path}")
                shutil.copytree(repo_path, self.workdir, dirs_exist_ok=True)
        except BaseException:
            await self.stop()  # a failed start must not leak the workspace
            raise

    @staticmethod
    def _env() -> dict[str, str]:
        # Make `python` mean the worker's own interpreter (like the sandbox image's
        # python), not whatever old python the host happens to have.
        env = dict(os.environ)
        env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def _resolve(self, path: str) -> Path:
        """Map a workspace-relative path to a real one, refusing to escape the workspace."""
        assert self.workdir is not None, "sandbox not started"
        p = (self.workdir / path).resolve()
        if not p.is_relative_to(self.workdir.resolve()):
            raise PermissionError(f"path escapes workspace: {path}")
        return p

    async def exec(self, cmd: str, timeout_s: float = 60) -> ExecResult:
        assert self.workdir is not None, "sandbox not started"
        proc = await asyncio.create_subprocess_shell(
            cmd,
            cwd=self.workdir,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,  # own process group, so we can kill children too
            env=self._env(),
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
            timed_out = False
        except TimeoutError:
            os.killpg(proc.pid, signal.SIGKILL)
            out, err = await proc.communicate()
            timed_out = True
        return ExecResult(
            exit_code=proc.returncode if not timed_out else 124,
            stdout=truncate(out.decode(errors="replace")),
            stderr=truncate(err.decode(errors="replace")),
            timed_out=timed_out,
        )

    async def write_file(self, path: str, content: str) -> None:
        p = self._resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)

    async def read_file(self, path: str) -> str:
        p = self._resolve(path)
        if not p.is_file():
            raise FileNotFoundError(path)
        return truncate(p.read_text(errors="replace"))

    async def stop(self) -> None:
        if self.workdir is not None:
            shutil.rmtree(self.workdir, ignore_errors=True)
            self.workdir = None
