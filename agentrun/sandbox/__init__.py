from agentrun.sandbox.base import ExecResult, Sandbox, SandboxError


def make_sandbox(backend: str, **docker_opts) -> Sandbox:
    """Factory used by executors: backend is 'docker' or 'local'."""
    if backend == "docker":
        from agentrun.sandbox.docker_sandbox import DockerSandbox

        return DockerSandbox(**docker_opts)
    if backend == "local":
        from agentrun.sandbox.local_sandbox import LocalSandbox

        return LocalSandbox()
    raise ValueError(f"unknown sandbox backend '{backend}' (docker | local)")


__all__ = ["ExecResult", "Sandbox", "SandboxError", "make_sandbox"]
