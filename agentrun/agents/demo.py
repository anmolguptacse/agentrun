"""Run ONE agent episode on one task and print the trace. No API server, DB or Redis.

    python -m agentrun.agents.demo tasks/off_by_one --model claude-haiku-5-5
    python -m agentrun.agents.demo tasks/off_by_one --sandbox docker

Needs Claude credentials: `ant auth login`, or ANTHROPIC_API_KEY in the environment.
"""

import argparse
import asyncio
import sys
from pathlib import Path

import anthropic

from agentrun.agents.claude_agent import AgentConfig, ClaudeAgent
from agentrun.envs.code_fix import CodeFixEnv
from agentrun.errors import NonRetryableError
from agentrun.sandbox import make_sandbox
from agentrun.tasks_loader import load_task_file


async def amain(args: argparse.Namespace) -> int:
    task_dir = Path(args.task)
    task = load_task_file(task_dir / "task.yaml")
    repo = task_dir.parent / task.repo_path if task.repo_path else None
    env = CodeFixEnv(make_sandbox(args.sandbox), task.instruction, repo, task.test_cmd)
    agent = ClaudeAgent(
        anthropic.AsyncAnthropic(),
        args.model,
        AgentConfig(max_steps=args.max_steps, effort=args.effort),
    )
    try:
        ep = await agent.run_episode(env)
    except NonRetryableError as e:
        print(
            f"error: {e}\n\nSet up credentials first: `ant auth login`, or set ANTHROPIC_API_KEY."
        )
        return 2
    finally:
        await env.close()

    for i, s in enumerate(ep.steps, 1):
        args_txt = {k: (v[:60] + "..." if isinstance(v, str) and len(v) > 60 else v)
                    for k, v in s.action.items() if k not in ("tool", "note")}  # fmt: skip
        if "note" in s.action:
            print(f"   💭 {s.action['note'][:200]}")
        print(f"{i:>2}. {s.action['tool']} {args_txt}")
        print("    → " + s.observation.strip().replace("\n", "\n      ")[:400])
    res = agent.to_execution_result(ep)
    print(f"\nstop={ep.stop}  reward={ep.reward}  steps={len(ep.steps)}")
    print(f"tokens in={res.tokens_in} out={res.tokens_out}  cost=${res.cost_usd:.4f}")
    return 0 if ep.reward == 1.0 else 1


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("task", help="task directory containing task.yaml")
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--sandbox", default="local", choices=["local", "docker"])
    ap.add_argument("--max-steps", type=int, default=30)
    ap.add_argument("--effort", default=None, choices=["low", "medium", "high"])
    sys.exit(asyncio.run(amain(ap.parse_args())))


if __name__ == "__main__":
    main()
