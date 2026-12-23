async def _create_task(client, name="off_by_one"):
    r = await client.post("/tasks", json={"name": name, "instruction": "Fix the bug."})
    assert r.status_code == 201, r.text
    return r.json()


async def test_create_and_list_tasks(client):
    task = await _create_task(client)
    assert task["env_type"] == "code_fix"

    r = await client.get("/tasks")
    assert [t["name"] for t in r.json()] == ["off_by_one"]

    r = await client.get(f"/tasks/{task['id']}")
    assert r.json()["id"] == task["id"]


async def test_duplicate_task_name_conflicts(client):
    await _create_task(client)
    r = await client.post("/tasks", json={"name": "off_by_one", "instruction": "x"})
    assert r.status_code == 409


async def test_create_run_is_queued_and_enqueued(client, queue):
    task = await _create_task(client)
    r = await client.post("/runs", json={"task_id": task["id"]})
    assert r.status_code == 201
    run = r.json()
    assert run["status"] == "queued"
    assert run["attempts"] == 0
    assert await queue.depth() == 1
    assert await queue.pop(timeout=0.1) == run["id"]


async def test_run_for_missing_task_404(client):
    r = await client.post("/runs", json={"task_id": "nope"})
    assert r.status_code == 404


async def test_cancel_queued_run(client):
    task = await _create_task(client)
    run = (await client.post("/runs", json={"task_id": task["id"]})).json()
    r = await client.post(f"/runs/{run['id']}/cancel")
    assert r.json()["status"] == "cancelled"
    # cancelling twice is a conflict
    assert (await client.post(f"/runs/{run['id']}/cancel")).status_code == 409


async def test_health_reports_queue(client):
    task = await _create_task(client)
    await client.post("/runs", json={"task_id": task["id"]})
    r = await client.get("/health")
    assert r.json() == {"status": "ok", "queue_depth": 1, "in_flight": 0}
