"""Python SDK for the AgentRun API.

    from agentrun.sdk import AgentRunClient

    ar = AgentRunClient("http://localhost:8000")
    ar.register_tasks("tasks/")
    run = ar.submit_run("off_by_one", model="claude-haiku-5-5")
    run = ar.wait_run(run["id"])
    print(run["status"], run["reward"])

    ev = ar.start_eval("nightly", models=["claude-haiku-5-5"], k=3)
    print(ar.wait_eval(ev["id"])["models"])

Tasks can be referred to by name or id everywhere.
"""

import time
from pathlib import Path
from typing import Any

import httpx

from agentrun.tasks_loader import find_task_files, load_task_file

FINAL_STATUSES = {"succeeded", "failed", "timeout", "cancelled"}


class AgentRunError(Exception):
    def __init__(self, status_code: int, detail: Any):
        super().__init__(f"HTTP {status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


class AgentRunClient:
    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        timeout: float = 30.0,
        http: httpx.Client | None = None,
    ):
        # `http` lets callers (and tests) inject a configured client.
        self.http = http or httpx.Client(base_url=base_url, timeout=timeout)

    def close(self) -> None:
        self.http.close()

    def __enter__(self) -> "AgentRunClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ------------------------------------------------------------------ plumbing
    def _request(self, method: str, path: str, **kwargs) -> Any:
        try:
            resp = self.http.request(method, path, **kwargs)
        except httpx.TransportError as e:
            raise AgentRunError(0, f"cannot reach AgentRun API: {e}") from e
        if resp.status_code >= 400:
            try:
                detail = resp.json().get("detail", resp.text)
            except ValueError:
                detail = resp.text
            raise AgentRunError(resp.status_code, detail)
        return resp.json()

    def health(self) -> dict:
        return self._request("GET", "/health")

    # ------------------------------------------------------------------ tasks
    def create_task(self, **fields) -> dict:
        return self._request("POST", "/tasks", json=fields)

    def list_tasks(self) -> list[dict]:
        return self._request("GET", "/tasks")

    def resolve_task_id(self, name_or_id: str) -> str:
        for t in self.list_tasks():
            if name_or_id in (t["id"], t["name"]):
                return t["id"]
        raise AgentRunError(404, f"no task named or with id '{name_or_id}'")

    def register_tasks(self, path: str | Path) -> list[tuple[str, str]]:
        """Register tasks/*/task.yaml files. Returns (name, 'created' | 'exists') pairs."""
        out = []
        for f in find_task_files(Path(path)):
            task = load_task_file(f)
            try:
                self.create_task(**task.model_dump())
                out.append((task.name, "created"))
            except AgentRunError as e:
                if e.status_code != 409:
                    raise
                out.append((task.name, "exists"))
        return out

    # ------------------------------------------------------------------ runs
    def submit_run(self, task: str, model: str = "claude-haiku-5-5") -> dict:
        task_id = self.resolve_task_id(task)
        return self._request("POST", "/runs", json={"task_id": task_id, "model": model})

    def get_run(self, run_id: str) -> dict:
        return self._request("GET", f"/runs/{run_id}")

    def list_runs(self, status: str | None = None, limit: int = 100) -> list[dict]:
        params: dict[str, Any] = {"limit": limit}
        if status:
            params["status_filter"] = status
        return self._request("GET", "/runs", params=params)

    def run_steps(self, run_id: str) -> list[dict]:
        return self._request("GET", f"/runs/{run_id}/steps")

    def cancel_run(self, run_id: str) -> dict:
        return self._request("POST", f"/runs/{run_id}/cancel")

    def wait_run(self, run_id: str, timeout_s: float = 900, poll_s: float = 1.0) -> dict:
        """Poll until the run reaches a final status. Raises TimeoutError otherwise."""
        deadline = time.monotonic() + timeout_s
        while True:
            run = self.get_run(run_id)
            if run["status"] in FINAL_STATUSES:
                return run
            if time.monotonic() >= deadline:
                raise TimeoutError(f"run {run_id} still {run['status']} after {timeout_s}s")
            time.sleep(poll_s)

    # ------------------------------------------------------------------ evals
    def start_eval(
        self,
        name: str,
        models: list[str],
        tasks: list[str] | None = None,
        k: int = 1,
    ) -> dict:
        body: dict[str, Any] = {"name": name, "models": models, "k": k}
        if tasks:
            body["task_ids"] = [self.resolve_task_id(t) for t in tasks]
        return self._request("POST", "/evals", json=body)

    def list_evals(self) -> list[dict]:
        return self._request("GET", "/evals")

    def get_eval(self, eval_id: str) -> dict:
        return self._request("GET", f"/evals/{eval_id}")

    def eval_report(self, eval_id: str) -> dict:
        return self._request("GET", f"/evals/{eval_id}/report")

    def wait_eval(
        self, eval_id: str, timeout_s: float = 3600, poll_s: float = 2.0, on_progress=None
    ) -> dict:
        """Poll until every run of the eval is final, then return the report."""
        deadline = time.monotonic() + timeout_s
        while True:
            progress = self.get_eval(eval_id)
            if on_progress:
                on_progress(progress)
            if progress["complete"]:
                return self.eval_report(eval_id)
            if time.monotonic() >= deadline:
                raise TimeoutError(f"eval {eval_id} not complete after {timeout_s}s")
            time.sleep(poll_s)
