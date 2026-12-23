# AgentRun

A mini platform to **run AI agents at scale, sandbox them, and evaluate them**.
You submit tasks ("fix this bug so the tests pass"), and AgentRun schedules
many agent runs concurrently, executes each in an isolated container, scores
the result, and stores a step-by-step trace.

```
CLI / SDK ──► FastAPI ──► Postgres (tasks, runs, steps)   ◄── source of truth
                 │
                 ▼
               Redis queue  (pending ──BLMOVE──► processing)  ◄── delivery
                 │
     ┌───────────┼───────────┐
   Worker      Worker      Worker      asyncio + semaphore (N runs each)
     │
   Agent loop (Claude) ──► Docker sandbox (no network, CPU/mem limits)
```

## Status

| Milestone | What | Status |
|---|---|---|
| M1 | API + DB (tasks, runs, steps) | ✅ |
| M2 | Redis queue + concurrent workers (timeouts, retries, cancel, crash recovery) | ✅ |
| M3 | Docker sandbox | ⏳ |
| M4 | RL environment + Claude agent | ⏳ |
| M5 | Eval harness (pass@k, cost, latency) | ⏳ |
| M6 | CLI + SDK | ⏳ |
| M7 | Observability (Prometheus, Grafana) | ⏳ |
| M8 | Hardening, load test, Alembic, CI | ⏳ |

## Quick start

**Tests (no Docker needed):**
```bash
uv venv --python 3.11 && uv pip install -e ".[dev]"
uv run pytest -v
```

**Full stack (needs Docker):**
```bash
docker compose up --build --scale worker=2
curl -X POST localhost:8000/tasks -H 'content-type: application/json' \
     -d '{"name":"demo","instruction":"Fix the bug."}'
curl -X POST localhost:8000/runs  -H 'content-type: application/json' \
     -d '{"task_id":"<id from above>"}'
curl localhost:8000/runs/<run id>          # queued -> running -> succeeded
curl localhost:8000/runs/<run id>/steps    # the agent's trace
```
API docs: http://localhost:8000/docs

## Design decisions

- **Postgres = truth, Redis = delivery.** Losing a Redis message never loses a run.
- **Reliable queue.** `BLMOVE` moves an id from `pending` to `processing` atomically;
  it's removed (acked) only after the result is saved.
- **At-least-once delivery, exactly-once execution.** A worker *claims* a run with
  `UPDATE runs SET status='running' WHERE id=? AND status='queued'`. Only one
  worker can win, so duplicate deliveries are dropped.
- **Backpressure.** Each worker only pops when it has a free semaphore slot.
  Scale out with more workers.
- **Failure handling.** Per-run timeout; retries with exponential backoff on
  infrastructure errors; cancellation is noticed while a run executes; a reaper
  requeues runs whose worker died.
- **Graceful shutdown.** SIGTERM stops taking new work and lets in-flight runs finish.

## Layout

```
agentrun/
  api/          FastAPI app, routes, schemas
  db/           SQLAlchemy models + session
  jobqueue/     Redis reliable queue
  worker/       scheduler loop, executors, reaper
  sandbox/ envs/ agents/ evals/ observability/ sdk/ cli/   (upcoming milestones)
tests/unit/     API, queue and worker tests (SQLite + fakeredis)
```
