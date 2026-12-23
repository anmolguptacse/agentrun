import json
import logging
import re
from pathlib import Path

import yaml
from prometheus_client import REGISTRY, Counter, Gauge, Histogram

from agentrun.observability import metrics
from agentrun.observability.logging import JsonFormatter, run_id_var
from agentrun.worker.executor import ExecutionResult, FakeExecutor, StepRecord
from tests.unit.test_worker import make_worker, run_worker_until_done

ROOT = Path(__file__).parents[2]


def sample(name: str, **labels) -> float:
    return REGISTRY.get_sample_value(name, labels or None) or 0.0


# ---------------------------------------------------------------------------- API
async def test_metrics_endpoint_reports_queue_and_http(client):
    task = (await client.post("/tasks", json={"name": "m", "instruction": "x"})).json()
    await client.post("/runs", json={"task_id": task["id"]})
    before = sample(
        "agentrun_http_requests_total", method="GET", route="/runs/{run_id}", status="404"
    )
    await client.get("/runs/does-not-exist")

    r = await client.get("/metrics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert "agentrun_queue_depth 1.0" in r.text
    after = sample(
        "agentrun_http_requests_total", method="GET", route="/runs/{run_id}", status="404"
    )
    assert after == before + 1
    # route TEMPLATE is the label, never the raw id (keeps cardinality bounded)
    assert "does-not-exist" not in r.text


# ---------------------------------------------------------------------------- worker
async def test_worker_records_run_metrics(queue, session_factory, make_runs):
    class Paid:
        async def execute(self, run, task):
            return ExecutionResult(
                reward=1.0,
                steps=[StepRecord({"tool": "run_shell"}), StepRecord({"tool": "_episode_end"})],
                tokens_in=1000,
                tokens_out=200,
                cost_usd=0.5,
            )

    base = {
        "ok": sample("agentrun_runs_finished_total", status="succeeded", model="fake"),
        "tin": sample("agentrun_tokens_total", model="fake", direction="in"),
        "cost": sample("agentrun_cost_usd_total", model="fake"),
        "dur": sample("agentrun_run_duration_seconds_count", status="succeeded"),
        "steps_sum": sample("agentrun_run_steps_sum"),
        "started": sample("agentrun_runs_started_total", model="fake"),
    }
    ids = await make_runs(3)
    await run_worker_until_done(make_worker(queue, session_factory, Paid()), session_factory, ids)

    assert (
        sample("agentrun_runs_finished_total", status="succeeded", model="fake") == base["ok"] + 3
    )
    assert sample("agentrun_runs_started_total", model="fake") == base["started"] + 3
    assert sample("agentrun_tokens_total", model="fake", direction="in") == base["tin"] + 3000
    assert sample("agentrun_cost_usd_total", model="fake") == base["cost"] + 1.5
    assert sample("agentrun_run_duration_seconds_count", status="succeeded") == base["dur"] + 3
    assert sample("agentrun_run_steps_sum") == base["steps_sum"] + 3  # internal _ steps excluded
    assert sample("agentrun_runs_active") == 0


async def test_retries_and_failures_counted(queue, session_factory, make_runs):
    retries = sample("agentrun_run_retries_total")
    failed = sample("agentrun_runs_finished_total", status="failed", model="fake")
    ids = await make_runs(1)
    ex = FakeExecutor(crash_rate=1.0, min_s=0, max_s=0)
    await run_worker_until_done(
        make_worker(queue, session_factory, ex, max_attempts=3), session_factory, ids
    )
    assert sample("agentrun_run_retries_total") == retries + 2  # attempts 1 and 2 retried
    assert sample("agentrun_runs_finished_total", status="failed", model="fake") == failed + 1


# ---------------------------------------------------------------------------- logging
async def test_logs_carry_run_id(queue, session_factory, make_runs):
    records: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(JsonFormatter().format(record))

    handler = Capture()
    logger = logging.getLogger("agentrun")
    logger.addHandler(handler)
    old_level = logger.level
    logger.setLevel(logging.INFO)
    try:
        ids = await make_runs(2)
        w = make_worker(queue, session_factory, FakeExecutor(success_rate=1.0))
        await run_worker_until_done(w, session_factory, ids)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(old_level)

    lines = [json.loads(r) for r in records]
    for rid in ids:
        mine = [ln for ln in lines if ln.get("run_id") == rid]
        assert any("started" in ln["msg"] for ln in mine)
        assert any("succeeded" in ln["msg"] for ln in mine)
    assert run_id_var.get() is None  # context didn't leak into the test's own context


def test_json_formatter_shape():
    rec = logging.LogRecord("agentrun.x", logging.WARNING, __file__, 1, "hello %s", ("w",), None)
    token = run_id_var.set("abc")
    try:
        entry = json.loads(JsonFormatter().format(rec))
    finally:
        run_id_var.reset(token)
    assert entry["msg"] == "hello w" and entry["level"] == "WARNING" and entry["run_id"] == "abc"


# ---------------------------------------------------------------------------- dashboards/alerts
def exposed_names() -> set[str]:
    names = set()
    instances = [v for v in vars(metrics).values() if isinstance(v, (Counter, Gauge, Histogram))]
    for m in instances:
        if m._type == "counter":
            names.add(m._name + "_total")
        elif m._type == "histogram":
            names |= {m._name + s for s in ("_bucket", "_sum", "_count")}
        else:
            names.add(m._name)
    return names


def referenced_names(text: str) -> set[str]:
    return set(re.findall(r"\bagentrun_[a-z_]+", text))


def test_dashboard_and_alerts_only_use_real_metrics():
    known = exposed_names()
    dashboard = (ROOT / "grafana" / "dashboards" / "agentrun.json").read_text()
    alerts = (ROOT / "prometheus" / "alerts.yml").read_text()
    for source, text in (("dashboard", dashboard), ("alerts", alerts)):
        unknown = referenced_names(text) - known
        assert not unknown, f"{source} references metrics that don't exist: {unknown}"


def test_alert_rules_well_formed():
    rules = yaml.safe_load((ROOT / "prometheus" / "alerts.yml").read_text())["groups"][0]["rules"]
    names = [r["alert"] for r in rules]
    assert "HighRunFailureRate" in names and len(set(names)) == len(names)
    for r in rules:
        assert r["expr"].strip() and r["annotations"]["summary"]


def test_dashboard_is_up_to_date():
    """The committed JSON must match what build_dashboard.py generates."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "build_dashboard", ROOT / "grafana" / "build_dashboard.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    committed = json.loads((ROOT / "grafana" / "dashboards" / "agentrun.json").read_text())
    assert committed == mod.build(), "run: python grafana/build_dashboard.py"
