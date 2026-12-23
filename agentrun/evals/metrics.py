"""Evaluation metrics.

pass@k: the probability that at least one of k attempts solves the task.
Naively you'd run exactly k attempts, but that's noisy. Instead run n >= k
attempts, count c successes, and use the unbiased estimator from the Codex
paper (Chen et al., 2021):

    pass@k = 1 - C(n - c, k) / C(n, k)

computed in a numerically stable product form. Averaged over tasks.
"""

import math


def pass_at_k(n: int, c: int, k: int) -> float:
    if not 0 <= c <= n:
        raise ValueError("need 0 <= c <= n")
    if k <= 0 or k > n:
        raise ValueError("need 1 <= k <= n")
    if n - c < k:
        return 1.0  # every size-k sample must contain a success
    # 1 - prod_{i=n-c+1}^{n} (1 - k/i)  ==  1 - C(n-c,k)/C(n,k)
    return 1.0 - math.prod(1.0 - k / i for i in range(n - c + 1, n + 1))


def percentile(values: list[float], q: float) -> float | None:
    """Linear-interpolated percentile, q in [0, 100]. None for an empty list."""
    if not values:
        return None
    xs = sorted(values)
    pos = (len(xs) - 1) * q / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None
