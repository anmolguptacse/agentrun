"""USD per 1M tokens (input, output), Anthropic first-party rates (Dec 2026).

Prompt-cache reads bill at ~0.1x input; cache writes (5-minute TTL) at ~1.25x input.
Update this table when prices change; unknown models are costed at 0 and logged.
"""

import logging

log = logging.getLogger("agentrun.pricing")

PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-6": (2.00, 10.00),
    "claude-opus-5-6": (4.00, 20.00),
    "claude-fable-5-2": (8.00, 40.00),
}

CACHE_READ_MULT = 0.1
CACHE_WRITE_MULT = 1.25


def cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
) -> float:
    if model not in PRICES:
        log.warning("no price for model %s; cost recorded as 0", model)
        return 0.0
    p_in, p_out = PRICES[model]
    return (
        input_tokens * p_in
        + cache_read_tokens * p_in * CACHE_READ_MULT
        + cache_write_tokens * p_in * CACHE_WRITE_MULT
        + output_tokens * p_out
    ) / 1_000_000
