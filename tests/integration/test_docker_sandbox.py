"""Real Docker tests. Skipped automatically where Docker isn't usable.

Run on a machine with Docker after:  make sandbox-image
"""

import time
from pathlib import Path

import pytest

from agentrun.sandbox.docker_sandbox import DockerSandbox

TASKS_DIR = Path(__file__).parents[2] / "tasks"


def _docker_ok() -> bool:
    try:
        import docker

        client = docker.from_env()
        client.ping()
        client.images.get("agentrun-sandbox:latest")
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _docker_ok(), reason="Docker unavailable or sandbox image not built (make sandbox-image)"
)


@pytest.fixture
async def sbx():
    s = DockerSandbox()
    await s.start(TASKS_DIR / "off_by_one" / "repo")
    yield s
    await s.stop()


async def test_runs_as_non_root_in_workspace(sbx):
    res = await sbx.exec("id -u && pwd && ls")
    uid, cwd, *files = res.stdout.split()
    assert uid == "1000" and cwd == "/workspace"
    assert "stats.py" in files


async def test_buggy_tests_fail_and_fix_passes(sbx):
    assert not (await sbx.exec("python -m pytest -q")).ok
    fixed = (TASKS_DIR / "off_by_one" / "solution" / "stats.py").read_text()
    await sbx.write_file("stats.py", fixed)
    assert (await sbx.exec("python -m pytest -q")).ok


async def test_no_network(sbx):
    fetch = "import urllib.request as u; u.urlopen('http://example.com', timeout=3)"
    res = await sbx.exec(f'python -c "{fetch}"')
    assert res.exit_code != 0


async def test_timeout(sbx):
    t0 = time.monotonic()
    res = await sbx.exec("sleep 60", timeout_s=1)
    assert res.timed_out
    assert time.monotonic() - t0 < 10


async def test_memory_limit_kills_hog():
    s = DockerSandbox(mem_limit="64m")
    await s.start()
    try:
        res = await s.exec('python -c "x = bytearray(500 * 1024 * 1024)"')
        assert res.exit_code != 0  # OOM-killed
    finally:
        await s.stop()


async def test_container_removed_on_stop():
    import docker

    s = DockerSandbox()
    await s.start()
    cid = s.container.id
    await s.stop()
    with pytest.raises(docker.errors.NotFound):
        docker.from_env().containers.get(cid)
