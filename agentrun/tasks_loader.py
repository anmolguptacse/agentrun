"""Load benchmark tasks from tasks/<name>/task.yaml files.

Register them with the API via the CLI (`agentrun task add tasks/`) or:
    python -m agentrun.tasks_loader tasks/ --api http://localhost:8000
"""

import argparse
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


def main() -> None:
    from agentrun.sdk import AgentRunClient

    ap = argparse.ArgumentParser(description="Register task.yaml files with the API")
    ap.add_argument("path", type=Path, help="tasks dir, one task dir, or a task.yaml")
    ap.add_argument("--api", default="http://localhost:8000")
    args = ap.parse_args()
    with AgentRunClient(args.api) as client:
        for name, status in client.register_tasks(args.path):
            print(f"{status:<8} {name}")


if __name__ == "__main__":
    main()
