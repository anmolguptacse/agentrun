"""Turn an eval's runs into a scored report.

How runs are counted (the choice matters, so it is explicit):
  - succeeded -> scored by its reward (1.0 = solved)
  - timeout   -> scored as unsolved (being too slow is the agent's failure)
  - failed    -> EXCLUDED from scores, reported as `infra_errors` (our failure,
                 e.g. sandbox crash or bad API key - not the model's)
  - cancelled -> excluded
  - queued / running -> eval not complete yet; scores cover finished runs only
"""

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from agentrun.db.models import Eval, Run, RunStatus, Step, Task
from agentrun.evals.metrics import mean, pass_at_k, percentile

SCORED = {RunStatus.SUCCEEDED, RunStatus.TIMEOUT}


@dataclass
class RunRow:
    model: str
    task_name: str
    status: RunStatus
    reward: float | None
    steps: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    latency_s: float | None

    @property
    def solved(self) -> bool:
        return self.status == RunStatus.SUCCEEDED and (self.reward or 0) >= 1.0


async def load_rows(session: AsyncSession, eval_id: str) -> list[RunRow]:
    step_counts = (
        select(Step.run_id, func.count().label("n"))
        .where(Step.action_json["tool"].as_string() != "_episode_end")
        .group_by(Step.run_id)
        .subquery()
    )
    q = (
        select(Run, Task.name, step_counts.c.n)
        .join(Task, Task.id == Run.task_id)
        .outerjoin(step_counts, step_counts.c.run_id == Run.id)
        .where(Run.eval_id == eval_id)
    )
    rows = []
    for run, task_name, n_steps in (await session.execute(q)).all():
        latency = None
        if run.started_at and run.finished_at:
            latency = (run.finished_at - run.started_at).total_seconds()
        rows.append(
            RunRow(run.model, task_name, run.status, run.reward, n_steps or 0, run.tokens_in,
                   run.tokens_out, run.cost_usd, latency)
        )  # fmt: skip
    return rows


def build_report(ev: Eval, rows: list[RunRow]) -> dict:
    status_counts: dict[str, int] = defaultdict(int)
    for r in rows:
        status_counts[r.status.value] += 1
    pending = status_counts.get("queued", 0) + status_counts.get("running", 0)

    by_model_task: dict[tuple[str, str], list[RunRow]] = defaultdict(list)
    for r in rows:
        by_model_task[(r.model, r.task_name)].append(r)

    models = []
    tasks = []
    for model in ev.models:
        mrows = [r for r in rows if r.model == model]
        scored = [r for r in mrows if r.status in SCORED]
        p1s, pks = [], []
        for (m, task_name), trs in sorted(by_model_task.items()):
            if m != model:
                continue
            ts = [r for r in trs if r.status in SCORED]
            n, c = len(ts), sum(r.solved for r in ts)
            p1 = pass_at_k(n, c, 1) if n >= 1 else None
            pk = pass_at_k(n, c, ev.k) if n >= ev.k else None
            if p1 is not None:
                p1s.append(p1)
            if pk is not None:
                pks.append(pk)
            tasks.append({"model": model, "task": task_name, "attempts": n, "solved": c,
                          "pass_at_1": p1})  # fmt: skip
        latencies = [r.latency_s for r in scored if r.latency_s is not None]
        models.append(
            {
                "model": model,
                "runs": len(mrows),
                "scored": len(scored),
                "infra_errors": sum(r.status == RunStatus.FAILED for r in mrows),
                "timeouts": sum(r.status == RunStatus.TIMEOUT for r in mrows),
                "pass_at_1": mean(p1s),
                f"pass_at_{ev.k}": mean(pks),
                "avg_steps": mean([r.steps for r in scored]),
                "avg_tokens_in": mean([r.tokens_in for r in scored]),
                "avg_tokens_out": mean([r.tokens_out for r in scored]),
                "total_cost_usd": round(sum(r.cost_usd for r in mrows), 6),
                "latency_p50_s": percentile(latencies, 50),
                "latency_p95_s": percentile(latencies, 95),
            }
        )
    return {
        "eval_id": ev.id,
        "name": ev.name,
        "k": ev.k,
        "complete": pending == 0,
        "status_counts": dict(status_counts),
        "models": models,
        "tasks": tasks,
    }


def format_report(report: dict) -> str:
    """Plain-text table for terminals (used by the CLI)."""
    k = report["k"]

    def f(x, fmt="{:.2f}"):
        return "-" if x is None else fmt.format(x)

    lines = [
        f"Eval {report['name']} ({report['eval_id'][:8]})  k={k}  "
        + ("complete" if report["complete"] else f"IN PROGRESS {report['status_counts']}"),
        "",
        f"{'model':<22}{'pass@1':>8}{f'pass@{k}':>8}{'steps':>7}{'tok_in':>9}{'tok_out':>9}"
        f"{'cost$':>9}{'p50 s':>8}{'p95 s':>8}{'errors':>8}",
    ]
    for m in report["models"]:
        lines.append(
            f"{m['model']:<22}{f(m['pass_at_1']):>8}{f(m[f'pass_at_{k}']):>8}"
            f"{f(m['avg_steps'], '{:.1f}'):>7}{f(m['avg_tokens_in'], '{:.0f}'):>9}"
            f"{f(m['avg_tokens_out'], '{:.0f}'):>9}{m['total_cost_usd']:>9.4f}"
            f"{f(m['latency_p50_s'], '{:.1f}'):>8}{f(m['latency_p95_s'], '{:.1f}'):>8}"
            f"{m['infra_errors'] + m['timeouts']:>8}"
        )
    lines += ["", f"{'task':<24}" + "".join(f"{m['model'][:14]:>16}" for m in report["models"])]
    cell = {(t["model"], t["task"]): t for t in report["tasks"]}
    for task in sorted({t["task"] for t in report["tasks"]}):
        row = f"{task:<24}"
        for m in report["models"]:
            t = cell.get((m["model"], task))
            score = f"{t['solved']}/{t['attempts']}" if t else "-"
            row += f"{score:>16}"
        lines.append(row)
    return "\n".join(lines)
