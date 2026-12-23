import time

import pytest

from agentrun.sandbox import SandboxError
from agentrun.sandbox.local_sandbox import LocalSandbox


@pytest.fixture
async def sbx():
    s = LocalSandbox()
    await s.start()
    yield s
    await s.stop()


async def test_exec_captures_output_and_exit_code(sbx):
    res = await sbx.exec("echo hi; echo oops >&2; exit 3")
    assert res.exit_code == 3
    assert res.stdout.strip() == "hi"
    assert res.stderr.strip() == "oops"
    assert not res.ok


async def test_exec_timeout_kills_command(sbx):
    t0 = time.monotonic()
    res = await sbx.exec("sleep 30", timeout_s=0.3)
    assert res.timed_out and res.exit_code == 124
    assert time.monotonic() - t0 < 5


async def test_write_then_read_file(sbx):
    await sbx.write_file("pkg/hello.py", "print('hi')\n")
    assert await sbx.read_file("pkg/hello.py") == "print('hi')\n"
    res = await sbx.exec("python pkg/hello.py")
    assert res.stdout.strip() == "hi"


async def test_cannot_escape_workspace(sbx):
    with pytest.raises(PermissionError):
        await sbx.write_file("../../evil.txt", "x")
    with pytest.raises(PermissionError):
        await sbx.read_file("/etc/passwd")


async def test_long_output_truncated(sbx):
    res = await sbx.exec("python -c \"print('x' * 50000)\"")
    assert len(res.stdout) < 11_000
    assert "truncated" in res.stdout


async def test_repo_copied_in_and_workspace_removed(tmp_path):
    (tmp_path / "a.txt").write_text("hello")
    s = LocalSandbox()
    await s.start(tmp_path)
    workdir = s.workdir
    assert await s.read_file("a.txt") == "hello"
    await s.write_file("a.txt", "changed")
    assert (tmp_path / "a.txt").read_text() == "hello"  # original task repo untouched
    await s.stop()
    await s.stop()  # safe to call twice
    assert not workdir.exists()


async def test_missing_repo_is_sandbox_error_and_no_leak(tmp_path):
    s = LocalSandbox()
    with pytest.raises(SandboxError):
        await s.start(tmp_path / "nope")
    assert s.workdir is None  # failed start cleaned up its temp dir
