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
| M3 | Docker sandbox + first benchmark task | ✅ |
| M4 | RL environment + Claude agent | ✅ |
| M5 | Eval harness (pass@k, cost, latency) + 10-task benchmark | ✅ |
| M6 | CLI + Python SDK | ✅ |
| M7 | Observability: Prometheus metrics, alerts, Grafana dashboard, JSON logs | ✅ |
| M8 | Hardening, load test, Alembic, CI | ✅ |

## Quick start

**Tests (no Docker needed):**
```bash
uv venv --python 3.11 && uv pip install -e ".[dev]"
uv run pytest -v
```

**Full stack (needs Docker):**
```bash
make up                                  # sandbox image + api + 2 workers
pip install -e .                         # installs the `agentrun` CLI
agentrun task add tasks/                 # register the 10 benchmark tasks
agentrun run submit off_by_one --wait    # one run
agentrun run logs <run-id>               # step-by-step trace
agentrun eval start --name haiku-vs-sonnet \
    -m claude-haiku-5-5 -m claude-sonnet-5-6 -k 3 --wait   # full eval + report
agentrun eval report <eval-id> --json
```
The default `sandbox` executor only runs the tests on the buggy repo (reward 0).
Set `AGENTRUN_EXECUTOR=agent` in `.env` to have a Claude agent fix the bug first.

**Python SDK:**
```python
from agentrun.sdk import AgentRunClient

ar = AgentRunClient("http://localhost:8000")
ev = ar.start_eval("nightly", models=["claude-haiku-5-5"], k=3)
report = ar.wait_eval(ev["id"])
print({m["model"]: m["pass_at_1"] for m in report["models"]})
```

**Run the agent once (no server, DB or Docker needed):**
```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
python -m agentrun.agents.demo tasks/off_by_one --model claude-haiku-5-5
```
Prints every step the agent took, the reward, tokens used and the cost.

API docs: http://localhost:8000/docs

**Monitoring** (started by `make up`):
- Grafana dashboard: http://localhost:3000 → AgentRun (queue, active runs, failure rate,
  throughput, reward by model, p50/p95 duration, steps, tokens, spend, API latency)
- Prometheus + alerts: http://localhost:9090/alerts (failure rate > 20%, backlog not
  draining, worker down, runs stuck in flight, spend > $20/hour)
- Logs are JSON lines carrying `run_id`: `docker compose logs worker | grep <run-id>`

**Real Docker sandbox tests** (skipped automatically without Docker):
```bash
make sandbox-image && pytest tests/integration -v
```

## Load test

500 runs submitted at once (10 tasks x 50 attempts), 8 concurrent runs per worker:

| | 2 workers | 4 workers |
|---|---|---|
| Succeeded | 500 / 500 | 500 / 500 |
| Drain time | 6.4 s | 2.7 s |
| Throughput | 78.6 runs/s | 182.3 runs/s |
| Queue wait p50 / p95 | 2.54 s / 5.77 s | 1.28 s / 2.37 s |
| End-to-end p50 / p95 | 2.70 s / 5.91 s | 1.40 s / 2.51 s |
| Retries | 0 | 0 |

No run was lost or executed twice (also checked in Postgres: every run has one attempt
and exactly the expected 3 steps).

Setup: Postgres 16, Redis 7, the API and separate worker processes on one shared Linux
server, without Docker. Measured on 2026-12-24 at commit `2f18f34`.

Limits: this measures scheduling overhead, not agent speed. It uses the `fake` executor,
where a run only sleeps 0.05-0.2 s (no LLM, no sandbox). Each setup was measured once, so
treat the numbers as indicative, not as a scaling claim. No workers were killed during the test.

Reproduce against a running stack that uses `AGENTRUN_EXECUTOR=fake`:
```bash
python scripts/loadtest.py --api http://localhost:8000 --k 50
```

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
- **Sandbox per run.** A fresh container: no network, memory/CPU/process limits,
  non-root, all capabilities dropped, every command wrapped in `timeout`.
  Always destroyed in a `finally`, even on timeout or cancel. Sandbox failures
  are infrastructure errors, so the worker retries them.
- **Gym-style environments.** `reset()` / `step(action)` / `final_reward()`, so the same
  env serves evaluation (score a model) and RL training (reward signal).
- **Reward-hacking guard.** Before grading, every file that can steer the test run (tests,
  `conftest.py`, pytest config, fake `pytest` modules) is deleted and the originals are
  restored, so editing the tests or adding a `conftest.py` that forces a pass scores 0.
  Known limit: tests import the agent's code into their own process, so code written to
  subvert that process (e.g. `os._exit(0)` on import) isn't caught.
- **Own agent loop.** Manual tool-use loop: per-step traces, step limit, token and
  dollar accounting, prompt caching (repeated prefix ~10x cheaper each turn).
  Partial tool calls (e.g. cut off by `max_tokens`) are never executed.
- **Retry only what can succeed.** Rate limits and network errors retry; a bad key,
  missing credentials or invalid request fails the run immediately.
- **Honest scoring.** pass@k uses the unbiased estimator (Chen et al. 2021), averaged
  per task. Timeouts count as failures (the agent's fault); infrastructure failures are
  excluded and reported separately (our fault, not the model's).
- **Validated benchmark.** A test checks every task: the buggy repo must fail its tests
  and the reference solution must pass them. A broken task can't silently skew results.
- **Observability built in.** Every worker exposes Prometheus metrics; labels are only
  model and status (never run ids) to keep cardinality bounded. Logs carry `run_id`
  through a context variable, so one run's lines can be pulled out across components.
  The dashboard is generated from code, and a test fails if a panel or alert references
  a metric that doesn't exist.
- **Pluggable backends.** `DockerSandbox` for real use; `LocalSandbox` (temp dir,
  NOT isolated) so the pipeline can be developed where Docker isn't available.

## Layout

```
agentrun/
  api/          FastAPI app, routes, schemas
  db/           SQLAlchemy models + session
  jobqueue/     Redis reliable queue
  worker/       scheduler loop, executors, reaper
  sandbox/      Sandbox interface, DockerSandbox, LocalSandbox
  tasks_loader.py  register tasks/*/task.yaml with the API
  envs/         Env interface, CodeFixEnv (reward = tests pass)
  agents/       Claude agent loop, tools, pricing, executor, demo
  evals/        pass@k metrics, report builder + text table
  sdk/          Python client (AgentRunClient)
  cli/          `agentrun` command (built on the SDK)
  observability/  Prometheus metrics, JSON logging with run_id
prometheus/     scrape config + alert rules
grafana/        dashboard generator (build_dashboard.py) + provisioning
sandbox/Dockerfile  image each sandbox container runs
tasks/<name>/   task.yaml + repo/ (buggy code + tests) + solution/   (10 tasks)
tests/unit/        API, queue, worker, sandbox tests (SQLite + fakeredis, no Docker)
tests/integration/ real Docker sandbox tests
```
