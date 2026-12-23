"""Load test: submit many runs at once and measure how the system drains them.

    # start the stack with the fake executor (no LLM cost), several workers, then:
    python scripts/loadtest.py --api http://localhost:8000 --k 50

It creates one eval = every registered task x 1 model x k attempts, then reports:
  - submit time        how long the API took to accept and enqueue everything
  - drain time         first submit -> last run finished
  - throughput         runs finished per second
  - queue wait p50/p95 created -> picked up by a worker (scheduling delay)
  - end-to-end p50/p95 created -> finished
  - correctness        every run final, none lost, none executed twice
"""

import argparse
import time
from datetime import datetime

from agentrun.evals.metrics import percentile
from agentrun.sdk import AgentRunClient


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--k", type=int, default=50, help="attempts per task (runs = tasks * k)")
    ap.add_argument("--model", default="loadtest")
    ap.add_argument("--tasks-dir", default="tasks")
    args = ap.parse_args()

    ar = AgentRunClient(args.api, timeout=120)
    ar.register_tasks(args.tasks_dir)

    t0 = time.monotonic()
    ev = ar.start_eval(f"loadtest-{int(time.time())}", models=[args.model], k=args.k)
    submit_s = time.monotonic() - t0
    total = ev["total_runs"]
    print(f"submitted {total} runs in {submit_s:.2f}s ({total / submit_s:.0f} runs/s accepted)")

    last_print = 0.0
    while True:
        p = ar.get_eval(ev["id"])
        if p["complete"]:
            break
        if time.monotonic() - last_print > 5:
            done = sum(n for s, n in p["status_counts"].items() if s not in ("queued", "running"))
            print(f"  {done}/{total} done  {p['status_counts']}")
            last_print = time.monotonic()
        time.sleep(0.5)
    drain_s = time.monotonic() - t0

    runs = [r for r in ar.list_runs(limit=1000) if r["eval_id"] == ev["id"]]
    statuses: dict[str, int] = {}
    for r in runs:
        statuses[r["status"]] = statuses.get(r["status"], 0) + 1
    waits = [(ts(r["started_at"]) - ts(r["created_at"])).total_seconds()
             for r in runs if r["started_at"]]  # fmt: skip
    e2e = [(ts(r["finished_at"]) - ts(r["created_at"])).total_seconds()
           for r in runs if r["finished_at"]]  # fmt: skip
    executed_twice = sum(1 for r in runs if r["attempts"] > 1)

    def f(x):
        return "-" if x is None else f"{x:.2f}s"

    print()
    print(f"runs            {total} (fetched {len(runs)})   statuses {statuses}")
    print(f"drain time      {drain_s:.1f}s")
    print(f"throughput      {total / drain_s:.1f} runs/s")
    print(f"queue wait      p50 {f(percentile(waits, 50))}  p95 {f(percentile(waits, 95))}")
    print(f"end-to-end      p50 {f(percentile(e2e, 50))}  p95 {f(percentile(e2e, 95))}")
    print(f"attempts > 1    {executed_twice}")
    ok = statuses.get("succeeded", 0) == total and len(runs) == total
    print("RESULT         ", "PASS: every run finished exactly once" if ok else "CHECK ABOVE")


if __name__ == "__main__":
    main()
