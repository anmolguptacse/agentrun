"""Worker process entrypoint:  python -m agentrun.worker.main  (or `agentrun-worker`).

Start several of these to scale out: docker compose up --scale worker=4
"""

import asyncio
import logging
import signal

from prometheus_client import start_http_server
from redis.asyncio import Redis

from agentrun.config import get_settings
from agentrun.db.session import create_tables, make_engine, make_session_factory
from agentrun.jobqueue.redis_queue import RunQueue
from agentrun.observability.logging import configure_logging
from agentrun.worker.executor import build_executor
from agentrun.worker.runner import Worker, reap_orphaned_runs, reap_stale_runs

log = logging.getLogger("agentrun.worker")


async def _reaper_loop(queue, sf, settings, stop: asyncio.Event):
    every_s = settings.reaper_interval_s
    while not stop.is_set():
        try:
            await reap_stale_runs(queue, sf, settings.run_timeout_s + settings.reaper_grace_s)
            await reap_orphaned_runs(queue, sf, settings.orphan_after_s)
        except Exception:
            log.exception("reaper error")
        try:
            await asyncio.wait_for(stop.wait(), timeout=every_s)
        except TimeoutError:
            pass


async def amain() -> None:
    settings = get_settings()
    if settings.worker_metrics_port:
        start_http_server(settings.worker_metrics_port)  # Prometheus scrapes :9100/metrics
        log.info("metrics on :%d/metrics", settings.worker_metrics_port)
    engine = make_engine(settings.database_url)
    if settings.auto_create_tables:
        await create_tables(engine)
    sf = make_session_factory(engine)
    redis = Redis.from_url(settings.redis_url)
    queue = RunQueue(redis)

    worker = Worker(
        queue,
        sf,
        build_executor(settings),
        concurrency=settings.worker_concurrency,
        run_timeout_s=settings.run_timeout_s,
        max_attempts=settings.max_attempts,
        retry_backoff_s=settings.retry_backoff_s,
    )

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)  # Ctrl+C / docker stop -> graceful shutdown

    # Stale = running longer than the timeout plus a grace period (its worker died).
    # Orphaned = queued in the DB but on no Redis list (the enqueue was lost).
    reaper = asyncio.create_task(_reaper_loop(queue, sf, settings, stop))
    await worker.run_forever(stop)
    await reaper
    await redis.aclose()
    await engine.dispose()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_format, settings.log_level)
    asyncio.run(amain())


if __name__ == "__main__":
    main()
