import random

import pytest
from sqlalchemy import select, update

from agentrun.db.models import Eval, Run, RunStatus
from agentrun.evals.metrics import pass_at_k, percentile
from agentrun.evals.report import RunRow, build_report, format_report
from agentrun.worker.executor import ExecutionResult
from tests.unit.test_worker import make_worker, run_worker_until_done


# --------------------------------------------------------------------------- metrics
def test_pass_at_k_known_values():
    assert pass_at_k(5, 0, 1) == 0.0
    assert pass_at_k(5, 5, 1) == 1.0
    assert pass_at_k(4, 2, 1) == pytest.approx(0.5)
    # 2 of 4 attempts solved: chance a random pair contains a success = 1 - C(2,2)/C(4,2)
    assert pass_at_k(4, 2, 2) == pytest.approx(1 - 1 / 6)
    assert pass_at_k(3, 1, 3) == 1.0


def test_pass_at_k_matches_brute_force():
    from itertools import combinations

    rng = random.Random(0)
    for _ in range(50):
        n = rng.randint(1, 8)
        outcomes = [rng.random() < 0.4 for _ in range(n)]
        k = rng.randint(1, n)
        combos = list(combinations(outcomes, k))
        brute = sum(any(c) for c in combos) / len(combos)
        assert pass_at_k(n, sum(outcomes), k) == pytest.approx(brute)


def test_pass_at_k_rejects_bad_input():
    with pytest.raises(ValueError):
        pass_at_k(2, 3, 1)
    with pytest.raises(ValueError):
        pass_at_k(2, 1, 3)


def test_percentile():
    assert percentile([], 50) is None
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([5], 95) == 5


# --------------------------------------------------------------------------- report
def row(model, task, status=RunStatus.SUCCEEDED, reward=1.0, latency=1.0):
    return RunRow(model, task, status, reward, 3, 1000, 100, 0.001, latency)


def test_report_scoring_rules():
    ev = Eval(id="e1", name="t", models=["a", "b"], task_ids=["x", "y"], k=2)
    rows = [
        # model a: task x solved 2/2, task y solved 1/2  -> pass@1 = (1 + .5)/2
        row("a", "x"), row("a", "x"),
        row("a", "y"), row("a", "y", reward=0.0),
        # model b: a timeout counts as unsolved; an infra failure is excluded
        row("b", "x", status=RunStatus.TIMEOUT, reward=None),
        row("b", "x", status=RunStatus.FAILED, reward=None),
        row("b", "x"),
        row("b", "y", reward=0.0), row("b", "y", reward=0.0),
    ]  # fmt: skip
    rep = build_report(ev, rows)
    a, b = rep["models"]
    assert rep["complete"]
    assert a["pass_at_1"] == pytest.approx(0.75)
    assert a["pass_at_2"] == pytest.approx(1.0)
    assert b["infra_errors"] == 1 and b["timeouts"] == 1
    assert b["scored"] == 4  # failed run not scored
    assert b["pass_at_1"] == pytest.approx((0.5 + 0.0) / 2)
    text = format_report(rep)
    assert "pass@2" in text and "2/2" in text


def test_report_in_progress():
    ev = Eval(id="e1", name="t", models=["a"], task_ids=["x"], k=1)
    rep = build_report(ev, [row("a", "x"), row("a", "x", status=RunStatus.QUEUED, reward=None)])
    assert not rep["complete"] and rep["status_counts"] == {"succeeded": 1, "queued": 1}


# --------------------------------------------------------------------------- API + worker
async def _make_tasks(client, n=3):
    ids = []
    for i in range(n):
        r = await client.post("/tasks", json={"name": f"t{i}", "instruction": "fix"})
        ids.append(r.json()["id"])
    return ids


async def test_create_eval_fans_out_runs(client, queue):
    await _make_tasks(client, 3)
    r = await client.post("/evals", json={"name": "smoke", "models": ["m1", "m2"], "k": 2})
    assert r.status_code == 201
    assert r.json()["total_runs"] == 3 * 2 * 2
    assert await queue.depth() == 12
    progress = (await client.get(f"/evals/{r.json()['id']}")).json()
    assert progress["status_counts"] == {"queued": 12} and not progress["complete"]


async def test_eval_validation(client):
    ids = await _make_tasks(client, 1)
    assert (await client.post("/evals", json={"name": "x", "models": []})).status_code == 422
    r = await client.post("/evals", json={"name": "x", "models": ["m"], "task_ids": ["nope"]})
    assert r.status_code == 404
    r = await client.post("/evals", json={"name": "x", "models": ["m"], "task_ids": ids, "k": 50})
    assert r.status_code == 201
    big = await client.post("/evals", json={"name": "x", "models": [f"m{i}" for i in range(50)],
                                             "task_ids": ids, "k": 50})  # fmt: skip
    assert big.status_code == 400  # 2500 runs > limit


async def test_eval_end_to_end_report(client, queue, session_factory):
    """Two fake 'models' with different skill run through the real worker."""
    await _make_tasks(client, 4)
    ev = await client.post("/evals", json={"name": "e2e", "models": ["good", "bad"], "k": 3})
    ev_id = ev.json()["id"]

    class SkillByModel:
        async def execute(self, run, task):
            return ExecutionResult(reward=1.0 if run.model == "good" else 0.0, tokens_in=500)

    async with session_factory() as s:
        ids = list((await s.scalars(select(Run.id))).all())
    w = make_worker(queue, session_factory, SkillByModel(), concurrency=8)
    await run_worker_until_done(w, session_factory, ids)

    rep = (await client.get(f"/evals/{ev_id}/report")).json()
    assert rep["complete"]
    good, bad = rep["models"]
    assert (good["model"], good["pass_at_1"], good["pass_at_3"]) == ("good", 1.0, 1.0)
    assert (bad["model"], bad["pass_at_1"]) == ("bad", 0.0)
    assert good["latency_p50_s"] is not None and good["avg_tokens_in"] == 500
    assert len(rep["tasks"]) == 4 * 2


async def test_report_404(client):
    assert (await client.get("/evals/nope/report")).status_code == 404


async def test_cancelled_runs_excluded(client, session_factory):
    await _make_tasks(client, 1)
    ev_id = (await client.post("/evals", json={"name": "c", "models": ["m"], "k": 2})).json()["id"]
    async with session_factory() as s:
        await s.execute(update(Run).values(status=RunStatus.CANCELLED))
        await s.commit()
    rep = (await client.get(f"/evals/{ev_id}/report")).json()
    assert rep["complete"] and rep["models"][0]["scored"] == 0
    assert rep["models"][0]["pass_at_1"] is None
