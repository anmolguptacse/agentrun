import asyncio
import time
from datetime import timedelta

from sqlalchemy import select, update

from agentrun.db.models import Run, RunStatus, Step, utcnow
from agentrun.worker.executor import ExecutionResult, FakeExecutor
from agentrun.worker.runner import Worker, reap_stale_runs


def make_worker(queue, sf, executor, **kw):
    kw.setdefault("pop_timeout_s", 0.05)
    kw.setdefault("cancel_poll_s", 0.05)
    kw.setdefault("retry_backoff_s", 0.01)
    return Worker(queue, sf, executor, **kw)


async def wait_all_final(sf, ids, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        async with sf() as s:
            statuses = (await s.scalars(select(Run.status).where(Run.id.in_(ids)))).all()
        if all(st.is_final for st in statuses):
            return
        await asyncio.sleep(0.02)
    raise AssertionError(f"runs not final in time: {statuses}")


async def run_worker_until_done(worker, sf, ids, timeout=10.0):
    stop = asyncio.Event()
    t = asyncio.create_task(worker.run_forever(stop))
    try:
        await wait_all_final(sf, ids, timeout)
    finally:
        stop.set()
        await t


async def get_runs(sf, ids):
    async with sf() as s:
        return {r.id: r for r in (await s.scalars(select(Run).where(Run.id.in_(ids)))).all()}


# ---------------------------------------------------------------------------- tests


async def test_runs_complete_and_store_steps(queue, session_factory, make_runs):
    ids = await make_runs(5)
    w = make_worker(queue, session_factory, FakeExecutor(success_rate=1.0, seed=0))
    await run_worker_until_done(w, session_factory, ids)

    runs = await get_runs(session_factory, ids)
    assert all(r.status == RunStatus.SUCCEEDED and r.reward == 1.0 for r in runs.values())
    assert all(r.attempts == 1 and r.finished_at is not None for r in runs.values())
    async with session_factory() as s:
        n_steps = len((await s.scalars(select(Step))).all())
    assert n_steps == 5 * 3
    assert await queue.depth() == 0 and await queue.in_flight() == 0


async def test_concurrency_is_faster_than_sequential(queue, session_factory, make_runs):
    """20 runs x 0.2s each: sequential = 4s; with 10 slots it should take ~0.4s."""
    ids = await make_runs(20)
    ex = FakeExecutor(min_s=0.2, max_s=0.2, success_rate=1.0)
    w = make_worker(queue, session_factory, ex, concurrency=10)
    start = time.monotonic()
    await run_worker_until_done(w, session_factory, ids)
    assert time.monotonic() - start < 2.0


async def test_concurrency_limit_respected(queue, session_factory, make_runs):
    peak = 0

    class Tracking:
        active = 0

        async def execute(self, run, task):
            nonlocal peak
            self.active += 1
            peak = max(peak, self.active)
            await asyncio.sleep(0.3)  # long enough that DB overhead can't hide overlap
            self.active -= 1
            return ExecutionResult(reward=1.0)

    ids = await make_runs(15)
    await run_worker_until_done(
        make_worker(queue, session_factory, Tracking(), concurrency=3), session_factory, ids
    )
    assert peak == 3


async def test_retry_then_succeed(queue, session_factory, make_runs):
    class FlakyOnce:
        calls = 0

        async def execute(self, run, task):
            self.calls += 1
            if self.calls == 1:
                raise ConnectionError("sandbox failed to start")
            return ExecutionResult(reward=1.0)

    ids = await make_runs(1)
    await run_worker_until_done(
        make_worker(queue, session_factory, FlakyOnce()), session_factory, ids
    )
    run = (await get_runs(session_factory, ids))[ids[0]]
    assert run.status == RunStatus.SUCCEEDED
    assert run.attempts == 2


async def test_fails_after_max_attempts(queue, session_factory, make_runs):
    ids = await make_runs(1)
    ex = FakeExecutor(crash_rate=1.0, min_s=0, max_s=0)
    await run_worker_until_done(
        make_worker(queue, session_factory, ex, max_attempts=3), session_factory, ids
    )
    run = (await get_runs(session_factory, ids))[ids[0]]
    assert run.status == RunStatus.FAILED
    assert run.attempts == 3
    assert "simulated infrastructure crash" in run.error
    assert await queue.in_flight() == 0


async def test_timeout(queue, session_factory, make_runs):
    ids = await make_runs(1)
    ex = FakeExecutor(min_s=5, max_s=5)
    await run_worker_until_done(
        make_worker(queue, session_factory, ex, run_timeout_s=0.2), session_factory, ids
    )
    run = (await get_runs(session_factory, ids))[ids[0]]
    assert run.status == RunStatus.TIMEOUT


async def test_cancel_while_running(queue, session_factory, make_runs):
    ids = await make_runs(1)
    w = make_worker(queue, session_factory, FakeExecutor(min_s=5, max_s=5))
    stop = asyncio.Event()
    t = asyncio.create_task(w.run_forever(stop))
    await asyncio.sleep(0.2)  # let it start running
    async with session_factory() as s:
        await s.execute(update(Run).values(status=RunStatus.CANCELLED))
        await s.commit()
    start = time.monotonic()
    while w.active:  # worker should notice within ~cancel_poll_s
        await asyncio.sleep(0.02)
    assert time.monotonic() - start < 1.0
    stop.set()
    await t
    assert (await get_runs(session_factory, ids))[ids[0]].status == RunStatus.CANCELLED


async def test_duplicate_delivery_runs_once(queue, session_factory, make_runs):
    """At-least-once delivery: the same id delivered twice must execute once."""
    calls = 0

    class Counting:
        async def execute(self, run, task):
            nonlocal calls
            calls += 1
            await asyncio.sleep(0.05)
            return ExecutionResult(reward=1.0)

    ids = await make_runs(1)
    await queue.enqueue(ids[0])  # duplicate
    await run_worker_until_done(
        make_worker(queue, session_factory, Counting()), session_factory, ids
    )
    await asyncio.sleep(0.2)  # give the duplicate time to be popped and dropped
    assert calls == 1


async def test_reaper_recovers_crashed_run(queue, session_factory, make_runs):
    ids = await make_runs(1)
    # Simulate a worker that popped + claimed the run, then died.
    await queue.pop(timeout=0.1)
    async with session_factory() as s:
        await s.execute(
            update(Run).values(
                status=RunStatus.RUNNING, attempts=1, started_at=utcnow() - timedelta(hours=1)
            )
        )
        await s.commit()

    assert await reap_stale_runs(queue, session_factory, older_than_s=60) == ids
    assert await queue.in_flight() == 0

    # A healthy worker now finishes it.
    w = make_worker(queue, session_factory, FakeExecutor(success_rate=1.0))
    await run_worker_until_done(w, session_factory, ids)
    run = (await get_runs(session_factory, ids))[ids[0]]
    assert run.status == RunStatus.SUCCEEDED and run.attempts == 2
