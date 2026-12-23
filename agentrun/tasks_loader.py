"""Load benchmark tasks from tasks/<name>/task.yaml and register them with the API.

    python -m agentrun.tasks_loader tasks/ --api http://localhost:8000

(The CLI in M6 wraps this as `agentrun task add`.)
"""

import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path

import yaml

from agentrun.api.schemas import TaskCreate


def load_task_file(path: Path) -> TaskCreate:
    data = yaml.safe_load(Path(path).read_text())
    return TaskCreate(**data)


def find_task_files(root: Path) -> list[Path]:
    root = Path(root)
    if root.is_file():
        return [root]
    if (root / "task.yaml").exists():
        return [root / "task.yaml"]
    return sorted(root.glob("*/task.yaml"))


def register(task: TaskCreate, api: str) -> str:
    req = urllib.request.Request(
        f"{api.rstrip('/')}/tasks",
        data=task.model_dump_json().encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as resp:
            return f"created {task.name} -> {json.load(resp)['id']}"
    except urllib.error.HTTPError as e:
        if e.code == 409:
            return f"exists  {task.name}"
        raise


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", type=Path, help="tasks dir, one task dir, or a task.yaml")
    ap.add_argument("--api", default="http://localhost:8000")
    args = ap.parse_args()
    for f in find_task_files(args.path):
        print(register(load_task_file(f), args.api))


if __name__ == "__main__":
    main()
