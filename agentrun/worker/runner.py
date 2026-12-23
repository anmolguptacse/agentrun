"""The worker: pulls run ids from Redis and executes runs concurrently.

Lifecycle of one run inside `handle()`:

  pop id ──► claim (queued -> running, atomically in Postgres)
         ──► execute with timeout, watching for cancellation
         ──► save result (succeeded / timeout / failed)  or  retry with backoff
         ──► ack (remove id from Redis processing list)
"""

import asyncio
import logging
import time
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from agentrun.db.models import Run, RunStatus, Step, Task, utcnow
from agentrun.errors import NonRetryableError
from agentrun.jobqueue.redis_queue import RunQueue
from agentrun.observability import metrics
from agentrun.observability.logging import run_id_var
from agentrun.worker.executor import ExecutionResult, Executor

log = logging.getLogger("agentrun.worker")


class RunCancelled(Exception):
    pass


class Worker:
    def __init__(
        self,
        queue: RunQueue,
        session_factory: async_sessionmaker,
        executor: Executor,
        concurrency: int = 8,
        run_timeout_s: float = 600.0,
        max_attempts: int = 3,
        retry_backoff_s: float = 2.0,
        cancel_poll_s: float = 1.0,
        pop_timeout_s: float = 1.0,
    ):
        self.queue = queue
        self.sf = session_factory
        self.executor = executor
        self.concurrency = concurrency
        self.run_timeout_s = run_timeout_s
        self.max_attempts = max_attempts
        self.retry_backoff_s = retry_backoff_s
        self.cancel_poll_s = cancel_poll_s
        self.pop_timeout_s = pop_timeout_s
        self.active = 0  # runs executing right now (exported as a metric in M7)

    # ------------------------------------------------------------------ main loop
    async def run_forever(self, stop: asyncio.Event) -> None:
        """Keep up to `concurrency` runs in flight until `stop` is set.

        The semaphore is the backpressure: we only pop a new id from Redis when
        there's a free slot, so a busy worker leaves work for other workers.
        """
        sem = asyncio.Semaphore(self.concurrency)
        in_flight: set[asyncio.Task] = set()

        def _done(t: asyncio.Task) -> None:
            in_flight.discard(t)
            sem.release()

        log.info("worker started (concurrency=%d)", self.concurrency)
        while not stop.is_set():
            await sem.acquire()
            if stop.is_set():
                sem.release()
                break
            run_id = await self.queue.pop(timeout=self.pop_timeout_s)
            if run_id is None:
                sem.release()
                continue
            t = asyncio.create_task(self.handle(run_id))
            in_flight.add(t)
            t.add_done_callback(_done)

        # Graceful shutdown: let in-flight runs finish instead of killing them.
        log.info("stopping; waiting for %d in-flight runs", len(in_flight))
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)

    # ------------------------------------------------------------------ one run
    async def handle(self, run_id: str) -> None:
        run_id_var.set(run_id)  # every log line for this run now carries run_id
        claimed = await self._claim(run_id)
        if claimed is None:
            # Already handled, cancelled, or taken by another worker. Drop the duplicate.
            await self.queue.ack(run_id)
            return
        run, task = claimed
        log.info("run %s started (attempt %d, model %s)", run_id, run.attempts, run.model)
        metrics.RUNS_STARTED.labels(run.model).inc()
        self.active += 1
        metrics.RUNS_ACTIVE.inc()
        t0 = time.monotonic()
        status: RunStatus | None = None  # final status to record; None = will be retried
        result: ExecutionResult | None = None
        try:
            try:
                async with asyncio.timeout(self.run_timeout_s):
                    result = await self._execute_watching_cancel(run, task)
            finally:
                elapsed = time.monotonic() - t0  # excludes DB writes and retry backoff
                self.active -= 1
                metrics.RUNS_ACTIVE.dec()
            await self._finish(run_id, RunStatus.SUCCEEDED, result=result)
            status = RunStatus.SUCCEEDED
        except TimeoutError:
            status = RunStatus.TIMEOUT
            await self._finish(run_id, status, error=f"timed out after {self.run_timeout_s}s")
        except RunCancelled:
            status = RunStatus.CANCELLED
            log.info("run %s cancelled", run_id)
        except NonRetryableError as e:
            status = RunStatus.FAILED
            log.error("run %s failed (not retryable): %s", run_id, e)
            await self._finish(run_id, status, error=str(e))
        except Exception as e:  # infrastructure error: retry if attempts remain
            status = await self._fail_or_retry(run_id, run.attempts, e)
            return  # _fail_or_retry handles ack
        finally:
            if status is not None:
                self._observe(status, run.model, elapsed, result)
        await self.queue.ack(run_id)

    @staticmethod
    def _observe(
        status: RunStatus, model: str, elapsed: float, result: ExecutionResult | None
    ) -> None:
        metrics.RUNS_FINISHED.labels(status.value, model).inc()
        metrics.RUN_DURATION.labels(status.value).observe(elapsed)
        if result is None:
            return
        steps = [s for s in result.steps if not s.action.get("tool", "").startswith("_")]
        metrics.RUN_STEPS.observe(len(steps))
        metrics.RUN_REWARD.labels(model).inc(result.reward)
        metrics.TOKENS.labels(model, "in").inc(result.tokens_in)
        metrics.TOKENS.labels(model, "out").inc(result.tokens_out)
        metrics.COST_USD.labels(model).inc(result.cost_usd)

    async def _claim(self, run_id: str) -> tuple[Run, Task] | None:
        """Atomically move queued -> running. Only one worker can win this UPDATE."""
        async with self.sf() as s:
            res = await s.execute(
                update(Run)
                .where(Run.id == run_id, Run.status == RunStatus.QUEUED)
                .values(
                    status=RunStatus.RUNNING,
                    attempts=Run.attempts + 1,
                    started_at=utcnow(),
                    error=None,
                )
            )
            await s.commit()
            if res.rowcount != 1:
                return None
            run = await s.get(Run, run_id)
            task = await s.get(Task, run.task_id)
            return run, task

    async def _execute_watching_cancel(self, run: Run, task: Task) -> ExecutionResult:
        exec_task = asyncio.create_task(self.executor.execute(run, task))
        try:
            while True:
                done, _ = await asyncio.wait({exec_task}, timeout=self.cancel_poll_s)
                if done:
                    return exec_task.result()
                if await self._status(run.id) == RunStatus.CANCELLED:
                    raise RunCancelled
        finally:
            # On timeout or cancel, stop the executor (it cleans up its sandbox).
            if not exec_task.done():
                exec_task.cancel()
                await asyncio.gather(exec_task, return_exceptions=True)

    async def _status(self, run_id: str) -> RunStatus | None:
        async with self.sf() as s:
            return await s.scalar(select(Run.status).where(Run.id == run_id))

    async def _finish(
        self,
        run_id: str,
        status: RunStatus,
        result: ExecutionResult | None = None,
        error: str | None = None,
    ) -> None:
        async with self.sf() as s:
            values: dict = {"status": status, "finished_at": utcnow(), "error": error}
            if result is not None:
                values |= {
                    "reward": result.reward,
                    "tokens_in": result.tokens_in,
                    "tokens_out": result.tokens_out,
                    "cost_usd": result.cost_usd,
                }
                s.add_all(
                    Step(
                        run_id=run_id,
                        idx=i,
                        action_json=st.action,
                        observation_text=st.observation,
                        duration_ms=st.duration_ms,
                    )
                    for i, st in enumerate(result.steps)
                )
            # Only finish runs still marked running (a cancel may have won the race).
            await s.execute(
                update(Run)
                .where(Run.id == run_id, Run.status == RunStatus.RUNNING)
                .values(**values)
            )
            await s.commit()
        log.info("run %s -> %s", run_id, status.value)

    async def _fail_or_retry(self, run_id: str, attempts: int, err: Exception) -> RunStatus | None:
        """Returns FAILED if out of attempts, None if the run was requeued."""
        msg = f"{type(err).__name__}: {err}"
        if attempts >= self.max_attempts:
            log.warning("run %s failed permanently: %s", run_id, msg)
            await self._finish(run_id, RunStatus.FAILED, error=msg)
            await self.queue.ack(run_id)
            return RunStatus.FAILED
        metrics.RUN_RETRIES.inc()
        delay = self.retry_backoff_s * 2 ** (attempts - 1)  # 2s, 4s, 8s ...
        log.warning(
            "run %s attempt %d failed (%s); retrying in %.1fs", run_id, attempts, msg, delay
        )
        async with self.sf() as s:
            await s.execute(
                update(Run)
                .where(Run.id == run_id, Run.status == RunStatus.RUNNING)
                .values(status=RunStatus.QUEUED, error=msg)
            )
            await s.commit()
        await asyncio.sleep(delay)
        # Enqueue first, then ack: the id is never in neither list, so a crash here can't lose it.
        await self.queue.enqueue(run_id)
        await self.queue.ack(run_id)
        return None


async def reap_stale_runs(
    queue: RunQueue, session_factory: async_sessionmaker, older_than_s: float
) -> list[str]:
    """Recover runs whose worker died: 'running' for longer than any run may take.

    Puts them back to 'queued' and re-delivers their ids. Safe to run from every
    worker: the conditional UPDATE means each stale run is reset only once.
    """
    cutoff = utcnow() - timedelta(seconds=older_than_s)
    async with session_factory() as s:
        stale = (
            await s.scalars(
                select(Run.id).where(Run.status == RunStatus.RUNNING, Run.started_at < cutoff)
            )
        ).all()
        reset = []
        for run_id in stale:
            res = await s.execute(
                update(Run)
                .where(Run.id == run_id, Run.status == RunStatus.RUNNING)
                .values(status=RunStatus.QUEUED, error="requeued by reaper (worker lost)")
            )
            if res.rowcount == 1:
                reset.append(run_id)
        await s.commit()
    for run_id in reset:
        await queue.redis.lrem("queue:runs:processing", 0, run_id)
        await queue.enqueue(run_id)
    if reset:
        metrics.REAPER_REQUEUED.inc(len(reset))
        log.warning("reaper requeued %d stale runs", len(reset))
    return reset


async def reap_orphaned_runs(
    queue: RunQueue, session_factory: async_sessionmaker, older_than_s: float
) -> list[str]:
    """Re-deliver runs that are 'queued' in Postgres but on no Redis list.

    How it happens: the API commits the run row, then crashes (or Redis blips)
    before LPUSH. Without this, such a run would sit in 'queued' forever.
    Enqueueing a run that turns out to be listed after all is harmless: the
    worker's atomic claim drops duplicates.
    """
    cutoff = utcnow() - timedelta(seconds=older_than_s)
    async with session_factory() as s:
        candidates = (
            await s.scalars(
                select(Run.id).where(Run.status == RunStatus.QUEUED, Run.created_at < cutoff)
            )
        ).all()
    orphans = [rid for rid in candidates if not await queue.is_listed(rid)]
    for rid in orphans:
        await queue.enqueue(rid)
    if orphans:
        metrics.REAPER_REQUEUED.inc(len(orphans))
        log.warning("reaper re-enqueued %d orphaned queued runs", len(orphans))
    return orphans
