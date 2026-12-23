"""FastAPI dependencies: give each request a DB session and the run queue.

Tests override these to use SQLite and an in-memory fake Redis.
"""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from agentrun.jobqueue.redis_queue import RunQueue


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


def get_queue(request: Request) -> RunQueue:
    return request.app.state.queue
