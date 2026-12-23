"""Shared test fixtures: a fresh SQLite DB + in-memory fake Redis per test.

No Docker, Postgres or real Redis needed to run the unit tests.
"""

import fakeredis
import httpx
import pytest
from sqlalchemy import event

from agentrun.api.main import create_app
from agentrun.db.models import Run, RunStatus, Task
from agentrun.db.session import create_tables, make_engine, make_session_factory
from agentrun.jobqueue.redis_queue import RunQueue


@pytest.fixture
async def session_factory(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")

    # Tests don't need crash-safety: skip fsync so each commit takes ~0ms, not ~100ms,
    # and use WAL so readers don't block writers (closer to how Postgres behaves).
    @event.listens_for(engine.sync_engine, "connect")
    def _fast_sqlite(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=OFF")
        cur.close()

    await create_tables(engine)
    yield make_session_factory(engine)
    await engine.dispose()


@pytest.fixture
async def queue():
    redis = fakeredis.FakeAsyncRedis()
    yield RunQueue(redis)
    await redis.aclose()


@pytest.fixture
async def client(session_factory, queue):
    app = create_app(use_lifespan=False)
    app.state.session_factory = session_factory
    app.state.queue = queue
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def make_runs(session_factory, queue):
    """Create one task and `n` queued runs (in DB and Redis). Returns run ids."""

    async def _make(n: int, task_name: str = "demo") -> list[str]:
        async with session_factory() as s:
            task = Task(name=task_name, instruction="fix the bug")
            s.add(task)
            await s.flush()
            runs = [Run(task_id=task.id, model="fake", status=RunStatus.QUEUED) for _ in range(n)]
            s.add_all(runs)
            await s.commit()
            ids = [r.id for r in runs]
        for rid in ids:
            await queue.enqueue(rid)
        return ids

    return _make
