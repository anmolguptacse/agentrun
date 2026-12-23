"""`agentrun` command-line tool (a thin layer over the Python SDK).

    agentrun task add tasks/
    agentrun run submit off_by_one --model claude-haiku-5-5 --wait
    agentrun run logs <run-id>
    agentrun eval start --name nightly -m claude-haiku-5-5 -m claude-sonnet-5-6 -k 3 --wait
    agentrun eval report <eval-id>

API address: --api, or the AGENTRUN_API environment variable (default http://localhost:8000).
"""

import json
from pathlib import Path

import typer

from agentrun.evals.report import format_report
from agentrun.sdk import AgentRunClient, AgentRunError

app = typer.Typer(help="Run, sandbox and evaluate AI agents.", no_args_is_help=True)
task_app = typer.Typer(help="Benchmark tasks.", no_args_is_help=True)
run_app = typer.Typer(help="Single agent runs.", no_args_is_help=True)
eval_app = typer.Typer(help="Evaluations (tasks x models x k).", no_args_is_help=True)
app.add_typer(task_app, name="task")
app.add_typer(run_app, name="run")
app.add_typer(eval_app, name="eval")


def make_client(api: str) -> AgentRunClient:  # tests replace this to inject a client
    return AgentRunClient(api)


@app.callback()
def _root(
    ctx: typer.Context,
    api: str = typer.Option("http://localhost:8000", envvar="AGENTRUN_API", help="API URL"),
):
    ctx.obj = make_client(api)


def _client(ctx: typer.Context) -> AgentRunClient:
    return ctx.obj


def _print_json(data) -> None:
    typer.echo(json.dumps(data, indent=2, default=str))


def _short(i: str) -> str:
    return i[:8]


# ---------------------------------------------------------------------------- misc
@app.command()
def health(ctx: typer.Context):
    """Check the API is up and show queue depth."""
    _print_json(_client(ctx).health())


# ---------------------------------------------------------------------------- tasks
@task_app.command("add")
def task_add(ctx: typer.Context, path: Path = typer.Argument(..., exists=True)):
    """Register task.yaml files (a tasks dir, one task dir, or one file)."""
    results = _client(ctx).register_tasks(path)
    for name, status in results:
        typer.echo(f"{status:<8} {name}")
    if not results:
        typer.echo("no task.yaml files found", err=True)
        raise typer.Exit(1)


@task_app.command("list")
def task_list(ctx: typer.Context):
    """List registered tasks."""
    for t in _client(ctx).list_tasks():
        typer.echo(f"{_short(t['id'])}  {t['name']:<24} {t['env_type']}")


# ---------------------------------------------------------------------------- runs
def _run_line(r: dict) -> str:
    reward = "-" if r["reward"] is None else f"{r['reward']:.1f}"
    return (
        f"{r['id']}  {r['status']:<10} reward={reward:<4} model={r['model']} "
        f"attempts={r['attempts']} cost=${r['cost_usd']:.4f}"
        + (f"\n  error: {r['error']}" if r.get("error") else "")
    )


@run_app.command("submit")
def run_submit(
    ctx: typer.Context,
    task: str = typer.Argument(..., help="task name or id"),
    model: str = typer.Option("claude-haiku-5-5", "--model", "-m"),
    wait: bool = typer.Option(False, "--wait", "-w", help="block until the run finishes"),
):
    """Queue one run of a task."""
    c = _client(ctx)
    run = c.submit_run(task, model=model)
    typer.echo(f"queued {run['id']}")
    if wait:
        run = c.wait_run(run["id"])
        typer.echo(_run_line(run))
        raise typer.Exit(0 if run["status"] == "succeeded" else 1)


@run_app.command("show")
def run_show(ctx: typer.Context, run_id: str):
    """Status, reward, tokens and cost of a run."""
    typer.echo(_run_line(_client(ctx).get_run(run_id)))


@run_app.command("list")
def run_list(
    ctx: typer.Context,
    status: str = typer.Option(None, "--status", "-s", help="filter, e.g. running"),
    limit: int = typer.Option(20, "--limit", "-n"),
):
    """Most recent runs."""
    for r in _client(ctx).list_runs(status=status, limit=limit):
        typer.echo(_run_line(r))


@run_app.command("logs")
def run_logs(
    ctx: typer.Context,
    run_id: str,
    full: bool = typer.Option(False, "--full", help="don't truncate observations"),
):
    """The step-by-step trace of a run: each action and what it returned."""
    steps = _client(ctx).run_steps(run_id)
    if not steps:
        typer.echo("(no steps recorded yet)")
    for s in steps:
        action = dict(s["action_json"])
        tool = action.pop("tool", "?")
        note = action.pop("note", None)
        if note:
            typer.secho(f"   {note}", fg=typer.colors.BRIGHT_BLACK)
        args = ", ".join(
            f"{k}={(v[:60] + '...') if isinstance(v, str) and len(v) > 60 and not full else v!r}"
            for k, v in action.items()
        )
        typer.secho(f"{s['idx']:>3}. {tool}({args})  [{s['duration_ms']} ms]", bold=True)
        obs = s["observation_text"].strip()
        if not full and len(obs) > 600:
            obs = obs[:600] + " ..."
        if obs:
            typer.echo("     " + obs.replace("\n", "\n     "))


@run_app.command("cancel")
def run_cancel(ctx: typer.Context, run_id: str):
    """Cancel a queued or running run."""
    typer.echo(_run_line(_client(ctx).cancel_run(run_id)))


# ---------------------------------------------------------------------------- evals
@eval_app.command("start")
def eval_start(
    ctx: typer.Context,
    name: str = typer.Option(..., "--name"),
    models: list[str] = typer.Option(..., "--model", "-m", help="repeat for several models"),
    tasks: list[str] = typer.Option(None, "--task", "-t", help="default: all tasks"),
    k: int = typer.Option(1, "-k", help="attempts per task per model"),
    wait: bool = typer.Option(False, "--wait", "-w", help="block and print the report"),
):
    """Run every task x every model x k attempts."""
    c = _client(ctx)
    ev = c.start_eval(name, models=models, tasks=tasks or None, k=k)
    typer.echo(f"eval {ev['id']}: {ev['total_runs']} runs queued")
    if wait:

        def progress(p):
            done = sum(n for s, n in p["status_counts"].items() if s not in ("queued", "running"))
            typer.echo(f"  {done}/{ev['total_runs']} done  {p['status_counts']}", err=True)

        typer.echo(format_report(c.wait_eval(ev["id"], on_progress=progress)))


@eval_app.command("status")
def eval_status(ctx: typer.Context, eval_id: str):
    """Progress of an eval."""
    _print_json(_client(ctx).get_eval(eval_id))


@eval_app.command("report")
def eval_report(
    ctx: typer.Context,
    eval_id: str,
    as_json: bool = typer.Option(False, "--json", help="machine-readable output"),
):
    """Scores: pass@1, pass@k, steps, tokens, cost, latency, per-task table."""
    report = _client(ctx).eval_report(eval_id)
    if as_json:
        _print_json(report)
    else:
        typer.echo(format_report(report))


@eval_app.command("list")
def eval_list(ctx: typer.Context):
    """All evals, newest first."""
    for e in _client(ctx).list_evals():
        typer.echo(f"{e['id']}  {e['name']:<20} models={','.join(e['models'])} k={e['k']} "
                   f"runs={e['total_runs']}")  # fmt: skip


def main() -> None:
    try:
        app()
    except AgentRunError as e:
        typer.secho(f"error: {e.detail}", fg=typer.colors.RED, err=True)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
