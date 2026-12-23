"""Prometheus metrics. One place defines every metric so names stay consistent
with grafana/ dashboards and prometheus/ alert rules (a test checks this).

Where they are exposed:
  API process     -> GET /metrics            (queue + HTTP metrics)
  each worker     -> :9100/metrics           (run metrics; Prometheus scrapes every replica)

Label cardinality is kept low on purpose: model names and statuses only,
never run ids or task ids (those belong in logs and the DB, not metrics).
"""

from prometheus_client import Counter, Gauge, Histogram

# --- queue (set by the API at scrape time) -------------------------------------------
QUEUE_DEPTH = Gauge("agentrun_queue_depth", "Runs waiting in the queue")
QUEUE_IN_FLIGHT = Gauge("agentrun_queue_in_flight", "Runs popped by a worker, not yet acked")

# --- runs (worker) --------------------------------------------------------------------
RUNS_ACTIVE = Gauge("agentrun_runs_active", "Runs executing right now in this worker")
RUNS_STARTED = Counter("agentrun_runs_started_total", "Run attempts started", ["model"])
RUNS_FINISHED = Counter(
    "agentrun_runs_finished_total", "Runs reaching a final status", ["status", "model"]
)
RUN_RETRIES = Counter("agentrun_run_retries_total", "Run attempts retried after an error")
RUN_DURATION = Histogram(
    "agentrun_run_duration_seconds",
    "Wall time of one run attempt",
    ["status"],
    buckets=(1, 5, 10, 30, 60, 120, 300, 600, 1200, 1800, float("inf")),
)
RUN_STEPS = Histogram(
    "agentrun_run_steps",
    "Agent actions per finished run",
    buckets=(1, 2, 5, 10, 15, 20, 30, 50, float("inf")),
)
RUN_REWARD = Counter(
    "agentrun_run_reward_total", "Sum of rewards (divide by finished runs = mean reward)", ["model"]
)
TOKENS = Counter("agentrun_tokens_total", "LLM tokens used", ["model", "direction"])
COST_USD = Counter("agentrun_cost_usd_total", "Estimated LLM spend in USD", ["model"])
REAPER_REQUEUED = Counter("agentrun_reaper_requeued_total", "Stale runs recovered by the reaper")

# --- HTTP (API) -----------------------------------------------------------------------
HTTP_REQUESTS = Counter(
    "agentrun_http_requests_total", "HTTP requests", ["method", "route", "status"]
)
HTTP_LATENCY = Histogram(
    "agentrun_http_request_duration_seconds",
    "HTTP request latency",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, float("inf")),
)

ALL_METRIC_NAMES = {
    m._name
    for m in (
        QUEUE_DEPTH, QUEUE_IN_FLIGHT, RUNS_ACTIVE, RUNS_STARTED, RUNS_FINISHED, RUN_RETRIES,
        RUN_DURATION, RUN_STEPS, RUN_REWARD, TOKENS, COST_USD, REAPER_REQUEUED,
        HTTP_REQUESTS, HTTP_LATENCY,
    )
}  # fmt: skip
