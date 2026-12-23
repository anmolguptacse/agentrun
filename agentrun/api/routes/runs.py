from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentrun.api.deps import get_queue, get_session
from agentrun.api.schemas import RunCreate, RunOut, StepOut
from agentrun.db.models import Run, RunStatus, Step, Task, utcnow
from agentrun.jobqueue.redis_queue import RunQueue

router = APIRouter(prefix="/runs", tags=["runs"])


@router.post("", response_model=RunOut, status_code=status.HTTP_201_CREATED)
async def create_run(
    body: RunCreate,
    session: AsyncSession = Depends(get_session),
    queue: RunQueue = Depends(get_queue),
):
    if await session.get(Task, body.task_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    run = Run(task_id=body.task_id, model=body.model, status=RunStatus.QUEUED)
    session.add(run)
    # Commit BEFORE enqueueing, so a worker that pops the id always finds the row.
    await session.commit()
    await queue.enqueue(run.id)
    return run


@router.get("", response_model=list[RunOut])
async def list_runs(
    status_filter: RunStatus | None = None,
    limit: int = 100,
    session: AsyncSession = Depends(get_session),
):
    q = select(Run).order_by(Run.created_at.desc()).limit(min(limit, 1000))
    if status_filter:
        q = q.where(Run.status == status_filter)
    return (await session.scalars(q)).all()


@router.get("/{run_id}", response_model=RunOut)
async def get_run(run_id: str, session: AsyncSession = Depends(get_session)):
    run = await session.get(Run, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    return run


@router.get("/{run_id}/steps", response_model=list[StepOut])
async def get_run_steps(run_id: str, session: AsyncSession = Depends(get_session)):
    if await session.get(Run, run_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    q = select(Step).where(Step.run_id == run_id).order_by(Step.idx)
    return (await session.scalars(q)).all()


@router.post("/{run_id}/cancel", response_model=RunOut)
async def cancel_run(run_id: str, session: AsyncSession = Depends(get_session)):
    run = await session.get(Run, run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    if run.status.is_final:
        raise HTTPException(status.HTTP_409_CONFLICT, f"run already {run.status.value}")
    # Queued runs are skipped by the worker. Running ones are stopped at the
    # worker's next check (the worker polls the status while a run executes).
    run.status = RunStatus.CANCELLED
    run.finished_at = utcnow()
    await session.commit()
    return run
