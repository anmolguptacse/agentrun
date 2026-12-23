"""The HTTP API. Run locally with:  uvicorn agentrun.api.main:app --reload"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from agentrun.api.routes import evals, runs, tasks
from agentrun.config import get_settings
from agentrun.db.session import create_tables, make_engine, make_session_factory
from agentrun.jobqueue.redis_queue import RunQueue


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    engine = make_engine(settings.database_url)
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

    @app.get("/health", tags=["meta"])
    async def health():
        return {
            "status": "ok",
            "queue_depth": await app.state.queue.depth(),
            "in_flight": await app.state.queue.in_flight(),
        }

    return app


app = create_app()
