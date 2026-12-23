"""All settings come from environment variables prefixed with AGENTRUN_.

Example: AGENTRUN_DATABASE_URL=postgresql+asyncpg://... overrides database_url.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGENTRUN_", env_file=".env", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./agentrun.db"
    redis_url: str = "redis://localhost:6379/0"

    # Worker behaviour
    worker_concurrency: int = 8  # max runs one worker process executes at the same time
    run_timeout_s: float = 600.0  # hard limit for a single run
    max_attempts: int = 3  # 1 try + 2 retries on infrastructure errors
    retry_backoff_s: float = 2.0  # base for exponential backoff between retries

    # Which executor the worker uses: "fake" (M2) -> "agent" (M4)
    executor: str = "fake"


@lru_cache
def get_settings() -> Settings:
    return Settings()
