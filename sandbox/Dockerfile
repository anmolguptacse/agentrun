# The image every sandbox container starts from.
# Build it once on the Docker host:  docker build -t agentrun-sandbox:latest sandbox/
FROM python:3.11-slim

RUN pip install --no-cache-dir pytest==8.* \
 && useradd --create-home --uid 1000 agent \
 && mkdir /workspace && chown agent:agent /workspace

USER agent
WORKDIR /workspace
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
CMD ["sleep", "infinity"]
