async def test_fifo_and_processing_list(queue):
    for i in range(3):
        await queue.enqueue(f"r{i}")
    assert await queue.pop(timeout=0.1) == "r0"  # first in, first out
    assert await queue.depth() == 2
    assert await queue.in_flight() == 1
    await queue.ack("r0")
    assert await queue.in_flight() == 0


async def test_pop_empty_returns_none(queue):
    assert await queue.pop(timeout=0.1) is None


async def test_requeue_stale_moves_back(queue):
    await queue.enqueue("r1")
    await queue.pop(timeout=0.1)  # a worker took it ... then crashed
    assert await queue.requeue_stale(["r1"]) == 1
    assert await queue.in_flight() == 0
    assert await queue.pop(timeout=0.1) == "r1"
