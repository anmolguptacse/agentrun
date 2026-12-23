from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentrun.api.deps import get_queue, get_session
from agentrun.config import get_settings
from agentrun.db.models import Eval, Run, RunStatus, Task
from agentrun.evals.report import build_report, load_rows
from agentrun.jobqueue.redis_queue import RunQueue

router = APIRouter(prefix="/evals", tags=["evals"])


class EvalCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    models: list[str] = Field(min_length=1)
    task_ids: list[str] | None = None  # None = every registered task
    k: int = Field(1, ge=1, le=50)  # attempts per (task, model)


class EvalOut(BaseModel):
    id: str
    name: str
    models: list[str]
    task_ids: list[str]
    k: int
    total_runs: int


@router.post("", response_model=EvalOut, status_code=status.HTTP_201_CREATED)
async def create_eval(
    body: EvalCreate,
    session: AsyncSession = Depends(get_session),
    queue: RunQueue = Depends(get_queue),
):
    if body.task_ids is None:
        tasks = (await session.scalars(select(Task).order_by(Task.name))).all()
    else:
        tasks = (await session.scalars(select(Task).where(Task.id.in_(body.task_ids)))).all()
        missing = set(body.task_ids) - {t.id for t in tasks}
        if missing:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown task ids: {sorted(missing)}")
    if not tasks:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "no tasks to evaluate")

    models = list(dict.fromkeys(body.models))  # dedupe, keep order
    total = len(tasks) * len(models) * body.k
    limit = get_settings().max_eval_runs
    if total > limit:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"eval would create {total} runs (limit {limit})"
        )

    ev = Eval(name=body.name, models=models, task_ids=[t.id for t in tasks], k=body.k)
    session.add(ev)
    await session.flush()
    runs = [
        Run(task_id=t.id, model=m, status=RunStatus.QUEUED, eval_id=ev.id)
        for t in tasks
        for m in models
        for _ in range(body.k)
    ]
    session.add_all(runs)
    await session.commit()  # commit before enqueueing (worker must find the rows)
    for r in runs:
        await queue.enqueue(r.id)
    return EvalOut(id=ev.id, name=ev.name, models=models, task_ids=ev.task_ids, k=ev.k,
                   total_runs=total)  # fmt: skip


@router.get("", response_model=list[EvalOut])
async def list_evals(session: AsyncSession = Depends(get_session)):
    evs = (await session.scalars(select(Eval).order_by(Eval.created_at.desc()))).all()
    return [
        EvalOut(id=e.id, name=e.name, models=e.models, task_ids=e.task_ids, k=e.k,
                total_runs=len(e.models) * len(e.task_ids) * e.k)
        for e in evs
    ]  # fmt: skip


async def _get_eval(session: AsyncSession, eval_id: str) -> Eval:
    ev = await session.get(Eval, eval_id)
    if ev is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "eval not found")
    return ev


@router.get("/{eval_id}/report")
async def eval_report(eval_id: str, session: AsyncSession = Depends(get_session)):
    ev = await _get_eval(session, eval_id)
    return build_report(ev, await load_rows(session, eval_id))


@router.get("/{eval_id}")
async def get_eval(eval_id: str, session: AsyncSession = Depends(get_session)):
    """Progress view: counts by status (cheap to poll)."""
    ev = await _get_eval(session, eval_id)
    report = build_report(ev, await load_rows(session, eval_id))
    return {
        "id": ev.id,
        "name": ev.name,
        "models": ev.models,
        "k": ev.k,
        "complete": report["complete"],
        "status_counts": report["status_counts"],
    }
