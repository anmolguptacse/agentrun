"""Generate grafana/dashboards/agentrun.json (dashboard as code).

    python grafana/build_dashboard.py

Edit the PANELS list below, then regenerate; don't hand-edit the JSON.
"""

import json
from pathlib import Path

DS = {"type": "prometheus", "uid": "prometheus"}

# (title, unit, [(promql, legend)], panel type, width)
PANELS = [
    ("Queue depth", "short", [("agentrun_queue_depth", "waiting"),
                              ("agentrun_queue_in_flight", "in flight")], "timeseries", 8),
    ("Active runs", "short", [("sum(agentrun_runs_active)", "all workers"),
                              ("agentrun_runs_active", "{{instance}}")], "timeseries", 8),
    ("Failure rate (10m)", "percentunit", [(
        'sum(rate(agentrun_runs_finished_total{status=~"failed|timeout"}[10m]))'
        " / sum(rate(agentrun_runs_finished_total[10m]))", "failed+timeout")], "stat", 8),
    ("Throughput by status (runs/min)", "short", [(
        "sum by (status) (rate(agentrun_runs_finished_total[5m])) * 60", "{{status}}")],
     "timeseries", 12),
    ("Mean reward by model", "percentunit", [(
        "sum by (model) (rate(agentrun_run_reward_total[30m]))"
        ' / sum by (model) (rate(agentrun_runs_finished_total{status=~"succeeded|timeout"}[30m]))',
        "{{model}}")], "timeseries", 12),
    ("Run duration p50 / p95", "s", [
        ("histogram_quantile(0.5, sum by (le) (rate(agentrun_run_duration_seconds_bucket[10m])))",
         "p50"),
        ("histogram_quantile(0.95, sum by (le) (rate(agentrun_run_duration_seconds_bucket[10m])))",
         "p95")], "timeseries", 12),
    ("Agent steps per run p50 / p95", "short", [
        ("histogram_quantile(0.5, sum by (le) (rate(agentrun_run_steps_bucket[30m])))", "p50"),
        ("histogram_quantile(0.95, sum by (le) (rate(agentrun_run_steps_bucket[30m])))", "p95")],
     "timeseries", 12),
    ("Tokens per minute by model", "short", [(
        "sum by (model, direction) (rate(agentrun_tokens_total[5m])) * 60",
        "{{model}} {{direction}}")], "timeseries", 12),
    ("LLM spend (USD, last 24h)", "currencyUSD", [(
        "sum by (model) (increase(agentrun_cost_usd_total[24h]))", "{{model}}")], "stat", 12),
    ("Retries and reaper recoveries (per 10m)", "short", [
        ("increase(agentrun_run_retries_total[10m])", "retries"),
        ("increase(agentrun_reaper_requeued_total[10m])", "reaped")], "timeseries", 12),
    ("API p95 latency by route", "s", [(
        "histogram_quantile(0.95, sum by (le, route) "
        "(rate(agentrun_http_request_duration_seconds_bucket[5m])))", "{{route}}")],
     "timeseries", 12),
]  # fmt: skip


def build() -> dict:
    panels, x, y, row_h = [], 0, 0, 0
    for i, (title, unit, targets, kind, w) in enumerate(PANELS, start=1):
        h = 4 if kind == "stat" else 8
        if x + w > 24:
            x, y = 0, y + row_h
            row_h = 0
        panels.append(
            {
                "id": i,
                "type": kind,
                "title": title,
                "datasource": DS,
                "gridPos": {"x": x, "y": y, "w": w, "h": h},
                "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
                "targets": [
                    {"datasource": DS, "expr": expr, "legendFormat": legend, "refId": chr(65 + j)}
                    for j, (expr, legend) in enumerate(targets)
                ],
            }
        )
        x += w
        row_h = max(row_h, h)
    return {
        "uid": "agentrun",
        "title": "AgentRun",
        "schemaVersion": 39,
        "time": {"from": "now-6h", "to": "now"},
        "refresh": "30s",
        "tags": ["agentrun"],
        "panels": panels,
    }


if __name__ == "__main__":
    out = Path(__file__).parent / "dashboards" / "agentrun.json"
    out.write_text(json.dumps(build(), indent=2) + "\n")
    print(f"wrote {out} ({len(PANELS)} panels)")
