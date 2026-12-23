"""All settings come from environment variables prefixed with AGENTRUN_.

Example: AGENTRUN_DATABASE_URL=postgresql+asyncpg://... overrides database_url.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGENTRUN_", env_file=".env", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./agentrun.db"
    # Dev convenience: create tables on startup. Production runs `alembic upgrade head`
    # instead (the `migrate` service in docker-compose) and sets this to false.
    auto_create_tables: bool = True
    redis_url: str = "redis://localhost:6379/0"

    # Worker behaviour
    worker_concurrency: int = 8  # max runs one worker process executes at the same time
    run_timeout_s: float = 600.0  # hard limit for a single run
    max_attempts: int = 3  # 1 try + 2 retries on infrastructure errors
    retry_backoff_s: float = 2.0  # base for exponential backoff between retries
    reaper_interval_s: float = 30.0  # how often each worker looks for lost runs
    reaper_grace_s: float = 60.0  # running longer than run_timeout_s + this = worker died
    orphan_after_s: float = 120.0  # queued this long but on no Redis list = enqueue was lost

    # FakeExecutor timing (load / chaos tests)
    fake_min_s: float = 0.05
    fake_max_s: float = 0.2

    # Which executor the worker uses: "fake" (M2), "sandbox" (M3), "agent" (M4)
    executor: str = "fake"

    # Sandbox (M3)
    sandbox_backend: str = "docker"  # "docker" (isolated) or "local" (dev/tests only, NOT isolated)
    sandbox_image: str = "agentrun-sandbox:latest"
    sandbox_mem_limit: str = "512m"
    sandbox_cpus: float = 1.0
    test_timeout_s: float = 120.0  # limit for running a task's test_cmd
    tasks_dir: str = "./tasks"  # relative task.repo_path values are resolved against this

    # Observability (M7)
    log_format: str = "text"  # "text" for humans, "json" for log pipelines
    log_level: str = "INFO"
    worker_metrics_port: int = 9100  # 0 disables the worker's /metrics server

    # Evals (M5)
    max_eval_runs: int = 2000  # refuse evals larger than this (cost guard)

    # Agent (M4)
    agent_max_steps: int = 30  # model turns per run
    agent_effort: str | None = None  # "low" | "medium" | "high"; None = model default


@lru_cache
def get_settings() -> Settings:
    return Settings()
