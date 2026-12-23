from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agentrun.api.deps import get_session
from agentrun.api.schemas import TaskCreate, TaskOut
from agentrun.db.models import Task

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post("", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
async def create_task(body: TaskCreate, session: AsyncSession = Depends(get_session)):
    exists = await session.scalar(select(Task).where(Task.name == body.name))
    if exists:
        raise HTTPException(status.HTTP_409_CONFLICT, f"task '{body.name}' already exists")
    task = Task(**body.model_dump())
    session.add(task)
    await session.commit()
    return task


@router.get("", response_model=list[TaskOut])
async def list_tasks(session: AsyncSession = Depends(get_session)):
    return (await session.scalars(select(Task).order_by(Task.created_at))).all()


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(task_id: str, session: AsyncSession = Depends(get_session)):
    task = await session.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    return task
