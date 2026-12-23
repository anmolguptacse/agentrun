"""Structured logging: one JSON object per line, with the current run_id attached.

    {"ts": "...", "level": "INFO", "logger": "agentrun.agent", "msg": "episode done ...",
     "run_id": "3f2a...", "worker": "worker-1"}

`run_id` comes from a context variable the worker sets for each run, so every
log line emitted while handling that run (worker, agent, sandbox) carries it
automatically, even across awaits. Find everything about a run with:
    docker compose logs worker | grep <run_id>      (or query it in Loki/ELK)
"""

import contextvars
import json
import logging
import os
import socket
from datetime import UTC, datetime

run_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("run_id", default=None)
WORKER_NAME = os.environ.get("HOSTNAME") or socket.gethostname()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "worker": WORKER_NAME,
        }
        run_id = run_id_var.get()
        if run_id:
            entry["run_id"] = run_id
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        run_id = run_id_var.get()
        return f"{line} [run={run_id[:8]}]" if run_id else line


def configure_logging(fmt: str = "text", level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    if fmt == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(TextFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # Third-party request logs are noisy at INFO.
    for noisy in ("httpx", "httpx2", "anthropic", "docker", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
