"""DockerSandbox: one throwaway container per run.

Isolation settings (each is an interview talking point):
  network_disabled   -> agent can't reach the internet or your services
  mem_limit/nano_cpus-> one runaway agent can't starve the machine
  pids_limit         -> blocks fork bombs
  cap_drop=ALL, no-new-privileges, non-root user -> limits damage from exploits
  `timeout` wrapper on every exec -> a hung command can't hang the run

The Docker SDK is synchronous, so calls go through asyncio.to_thread to keep
the worker's event loop free for other runs.
"""

import asyncio
import io
import shlex
import tarfile
from pathlib import Path

from agentrun.sandbox.base import ExecResult, SandboxError, truncate

WORKSPACE = "/workspace"
SANDBOX_UID = 1000  # matches the `agent` user in sandbox/Dockerfile


def _tar_directory(src: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:

        def _owned_by_agent(info: tarfile.TarInfo) -> tarfile.TarInfo:
            info.uid = info.gid = SANDBOX_UID
            info.uname = info.gname = "agent"
            return info

        for item in sorted(src.iterdir()):
            tar.add(item, arcname=item.name, filter=_owned_by_agent)
    return buf.getvalue()


def _tar_single_file(name: str, content: bytes) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        info = tarfile.TarInfo(name)
        info.size = len(content)
        info.uid = info.gid = SANDBOX_UID
        info.mode = 0o644
        tar.addfile(info, io.BytesIO(content))
    return buf.getvalue()


class DockerSandbox:
    def __init__(
        self,
        image: str = "agentrun-sandbox:latest",
        mem_limit: str = "512m",
        cpus: float = 1.0,
        pids_limit: int = 256,
        network: bool = False,
        client=None,
    ):
        self.image = image
        self.mem_limit = mem_limit
        self.cpus = cpus
        self.pids_limit = pids_limit
        self.network = network
        self._client = client
        self.container = None

    @property
    def client(self):
        if self._client is None:
            import docker  # imported lazily so the rest of the app works without it

            self._client = docker.from_env()
        return self._client

    async def start(self, repo_path: Path | None = None) -> None:
        try:
            self.container = await asyncio.to_thread(
                self.client.containers.run,
                self.image,
                command=["sleep", "infinity"],
                detach=True,
                network_disabled=not self.network,
                mem_limit=self.mem_limit,
                nano_cpus=int(self.cpus * 1e9),
                pids_limit=self.pids_limit,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
                working_dir=WORKSPACE,
                labels={"agentrun": "sandbox"},  # lets us find & clean leaked containers
            )
            if repo_path is not None:
                if not Path(repo_path).is_dir():
                    raise SandboxError(f"task repo not found: {repo_path}")
                data = _tar_directory(Path(repo_path))
                ok = await asyncio.to_thread(self.container.put_archive, WORKSPACE, data)
                if not ok:
                    raise SandboxError("failed to copy task repo into sandbox")
        except SandboxError:
            await self.stop()
            raise
        except Exception as e:  # docker errors -> SandboxError so the worker retries
            await self.stop()
            raise SandboxError(f"could not start sandbox: {e}") from e

    async def exec(self, cmd: str, timeout_s: float = 60) -> ExecResult:
        if self.container is None:
            raise SandboxError("sandbox not started")
        # coreutils `timeout` kills the command inside the container if it hangs;
        # exit code 124 = timed out, 137 = killed by --kill-after.
        wrapped = ["timeout", "--kill-after=5", f"{timeout_s}s", "bash", "-c", cmd]
        res = await asyncio.to_thread(
            self.container.exec_run, wrapped, demux=True, workdir=WORKSPACE
        )
        out, err = res.output if res.output else (None, None)
        return ExecResult(
            exit_code=res.exit_code,
            stdout=truncate((out or b"").decode(errors="replace")),
            stderr=truncate((err or b"").decode(errors="replace")),
            timed_out=res.exit_code in (124, 137),
        )

    async def write_file(self, path: str, content: str) -> None:
        if self.container is None:
            raise SandboxError("sandbox not started")
        full = Path(WORKSPACE, path)
        if ".." in Path(path).parts:
            raise PermissionError(f"path escapes workspace: {path}")
        await self.exec(f"mkdir -p {shlex.quote(str(full.parent))}")
        data = _tar_single_file(full.name, content.encode())
        await asyncio.to_thread(self.container.put_archive, str(full.parent), data)

    async def read_file(self, path: str) -> str:
        if ".." in Path(path).parts:
            raise PermissionError(f"path escapes workspace: {path}")
        res = await self.exec(f"cat -- {shlex.quote(path)}")
        if res.exit_code != 0:
            raise FileNotFoundError(path)
        return res.stdout

    async def stop(self) -> None:
        if self.container is not None:
            c, self.container = self.container, None
            try:
                await asyncio.to_thread(c.remove, force=True)
            except Exception:
                pass  # already gone


def cleanup_leaked_sandboxes(client=None) -> int:
    """Remove sandbox containers left behind by crashed workers."""
    import docker

    client = client or docker.from_env()
    leaked = client.containers.list(all=True, filters={"label": "agentrun=sandbox"})
    for c in leaked:
        c.remove(force=True)
    return len(leaked)
