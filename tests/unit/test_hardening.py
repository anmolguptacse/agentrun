"""M8 hardening: migrations match the models; lost enqueues are recovered."""

from datetime import timedelta
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import update

from agentrun.db.models import Base, Run, RunStatus, utcnow
from agentrun.worker.executor import FakeExecutor
from agentrun.worker.runner import reap_orphaned_runs
from tests.unit.test_worker import get_runs, make_worker, run_worker_until_done

ROOT = Path(__file__).parents[2]


# ---------------------------------------------------------------------------- migrations
def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_migrations_match_models(tmp_path):
    """`alembic upgrade head` on an empty DB must produce exactly the models' schema.

    Fails when someone changes a model but forgets to add a migration.
    """
    db = tmp_path / "mig.db"
    command.upgrade(_alembic_cfg(f"sqlite+aiosqlite:///{db}"), "head")
    engine = sa.create_engine(f"sqlite:///{db}")
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == [], f"models and migrations differ; run alembic revision --autogenerate: {diff}"


def test_migrations_downgrade_cleanly(tmp_path):
    cfg = _alembic_cfg(f"sqlite+aiosqlite:///{tmp_path / 'down.db'}")
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'down.db'}")
    assert set(sa.inspect(engine).get_table_names()) <= {"alembic_version"}
    engine.dispose()


# ---------------------------------------------------------------------------- orphans
async def _age_runs(sf, seconds: float) -> None:
    async with sf() as s:
        await s.execute(update(Run).values(created_at=utcnow() - timedelta(seconds=seconds)))
        await s.commit()


async def test_orphaned_queued_run_is_recovered(queue, session_factory, make_runs):
    ids = await make_runs(2)
    # Simulate "API committed the row, then crashed before LPUSH" for the first run.
    await queue.redis.lrem("queue:runs", 0, ids[0])
    await _age_runs(session_factory, 600)

    assert await reap_orphaned_runs(queue, session_factory, older_than_s=120) == [ids[0]]
    assert await queue.depth() == 2  # recovered + the one that was never lost

    w = make_worker(queue, session_factory, FakeExecutor(success_rate=1.0))
    await run_worker_until_done(w, session_factory, ids)
    runs = await get_runs(session_factory, ids)
    assert all(r.status == RunStatus.SUCCEEDED and r.attempts == 1 for r in runs.values())


async def test_orphan_reaper_ignores_young_and_listed_runs(queue, session_factory, make_runs):
    ids = await make_runs(2)
    await queue.redis.lrem("queue:runs", 0, ids[0])
    # Young (just created): the API may simply not have enqueued it yet.
    assert await reap_orphaned_runs(queue, session_factory, older_than_s=120) == []
    await _age_runs(session_factory, 600)
    # Popped by a worker (on the processing list) counts as listed.
    await queue.pop(timeout=0.1)
    assert await reap_orphaned_runs(queue, session_factory, older_than_s=120) == [ids[0]]


async def test_orphan_reaper_skips_final_runs(queue, session_factory, make_runs):
    await make_runs(1)
    await queue.redis.delete("queue:runs")
    async with session_factory() as s:
        await s.execute(update(Run).values(status=RunStatus.SUCCEEDED))
        await s.commit()
    await _age_runs(session_factory, 600)
    assert await reap_orphaned_runs(queue, session_factory, older_than_s=120) == []
