# One image for both the API server and the worker (different `command` in compose).
FROM python:3.11-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

COPY pyproject.toml README.md ./
COPY agentrun ./agentrun
COPY alembic.ini ./
COPY alembic ./alembic
RUN pip install .

CMD ["uvicorn", "agentrun.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
