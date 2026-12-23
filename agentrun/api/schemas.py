"""Request/response shapes for the HTTP API (validated by Pydantic)."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from agentrun.db.models import RunStatus


class TaskCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    instruction: str
    env_type: str = "code_fix"
    repo_path: str | None = None
    test_cmd: str = "pytest -q"


class TaskOut(TaskCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str
    created_at: datetime


class RunCreate(BaseModel):
    task_id: str
    model: str = "claude-haiku-5-5"


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    task_id: str
    model: str
    status: RunStatus
    reward: float | None
    attempts: int
    error: str | None
    tokens_in: int
    tokens_out: int
    cost_usd: float
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    eval_id: str | None


class StepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    idx: int
    action_json: dict
    observation_text: str
    duration_ms: int
    created_at: datetime
