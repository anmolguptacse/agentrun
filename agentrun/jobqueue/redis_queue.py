"""A reliable work queue on top of Redis lists.

Why two lists?
  queue:runs             -> runs waiting to be picked up
  queue:runs:processing  -> runs a worker has taken but not finished

`pop` atomically MOVES an id from the first list to the second (BLMOVE).
If a worker crashes mid-run, its id is still in `processing`, so it can be
recovered with `requeue_stale`. Without this, a crash would silently lose work.

Postgres stays the source of truth; Redis only delivers run ids to workers.
"""

from redis.asyncio import Redis

PENDING = "queue:runs"
PROCESSING = "queue:runs:processing"


class RunQueue:
    def __init__(self, redis: Redis):
        self.redis = redis

    async def enqueue(self, run_id: str) -> None:
        # LPUSH + pop from the RIGHT = first in, first out
        await self.redis.lpush(PENDING, run_id)

    async def pop(self, timeout: float = 1.0) -> str | None:
        """Block up to `timeout` seconds for the next run id."""
        run_id = await self.redis.blmove(PENDING, PROCESSING, timeout, "RIGHT", "LEFT")
        if run_id is None:
            return None
        return run_id.decode() if isinstance(run_id, bytes) else run_id

    async def ack(self, run_id: str) -> None:
        """Mark a run as fully handled: remove it from the processing list."""
        await self.redis.lrem(PROCESSING, 1, run_id)

    async def depth(self) -> int:
        return await self.redis.llen(PENDING)

    async def in_flight(self) -> int:
        return await self.redis.llen(PROCESSING)

    async def is_listed(self, run_id: str) -> bool:
        """True if the id is waiting or being processed (on either Redis list)."""
        for key in (PENDING, PROCESSING):
            if await self.redis.lpos(key, run_id) is not None:
                return True
        return False

    async def requeue_stale(self, run_ids: list[str]) -> int:
        """Move given ids from processing back to pending (used after a worker crash)."""
        moved = 0
        for run_id in run_ids:
            if await self.redis.lrem(PROCESSING, 1, run_id):
                await self.enqueue(run_id)
                moved += 1
        return moved
