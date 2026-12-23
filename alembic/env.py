"""Alembic environment: async engine, URL from AgentRun settings, models' metadata."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from agentrun.config import get_settings
from agentrun.db.models import Base

config = context.config
if config.config_file_name is not None:
    # Don't disable loggers that already exist (e.g. when migrations run in-process).
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _url() -> str:
    # An explicit -x url=... or sqlalchemy.url (used by tests) wins over settings.
    return config.get_main_option("sqlalchemy.url") or get_settings().database_url


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True,
                      render_as_batch=True)  # fmt: skip
    with context.begin_transaction():
        context.run_migrations()


def _do_run(connection) -> None:
    # render_as_batch lets ALTER TABLE work on SQLite (used in dev and tests).
    context.configure(connection=connection, target_metadata=target_metadata,
                      render_as_batch=True)  # fmt: skip
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(_url())
    async with engine.connect() as conn:
        await conn.run_sync(_do_run)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
