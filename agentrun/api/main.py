"""The HTTP API. Run locally with:  uvicorn agentrun.api.main:app --reload"""

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from redis.asyncio import Redis

from agentrun.api.routes import evals, runs, tasks
from agentrun.config import get_settings
from agentrun.db.session import create_tables, make_engine, make_session_factory
from agentrun.jobqueue.redis_queue import RunQueue
from agentrun.observability import metrics
from agentrun.observability.logging import configure_logging


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_format, settings.log_level)
    engine = make_engine(settings.database_url)
    if settings.auto_create_tables:
        await create_tables(engine)
    redis = Redis.from_url(settings.redis_url)
    app.state.session_factory = make_session_factory(engine)
    app.state.queue = RunQueue(redis)
    yield
    await redis.aclose()
    await engine.dispose()


def create_app(lifespan=lifespan) -> FastAPI:
    """`lifespan` sets up app.state (DB + queue); tests pass their own or None."""
    app = FastAPI(title="AgentRun", version="0.1.0", lifespan=lifespan)
    app.include_router(tasks.router)
    app.include_router(runs.router)
    app.include_router(evals.router)

    @app.middleware("http")
    async def http_metrics(request: Request, call_next):
        t0 = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            # Label by route TEMPLATE (/runs/{run_id}), never the raw path: raw paths
            # contain ids and would create one time series per run.
            route = request.scope.get("route")
            path = getattr(route, "path", "unmatched")
            if path != "/metrics":
                metrics.HTTP_REQUESTS.labels(request.method, path, str(status)).inc()
                metrics.HTTP_LATENCY.labels(request.method, path).observe(time.perf_counter() - t0)

    @app.get("/metrics", include_in_schema=False)
    async def prometheus_metrics():
        # Queue gauges are read from Redis at scrape time, so they're always fresh.
        metrics.QUEUE_DEPTH.set(await app.state.queue.depth())
        metrics.QUEUE_IN_FLIGHT.set(await app.state.queue.in_flight())
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/health", tags=["meta"])
    async def health():
        return {
            "status": "ok",
            "queue_depth": await app.state.queue.depth(),
            "in_flight": await app.state.queue.in_flight(),
        }

    return app


app = create_app()
