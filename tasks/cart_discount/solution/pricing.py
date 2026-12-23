def apply_discount(amount: float, percent: float) -> float:
    """Reduce `amount` by `percent` percent (e.g. 10 means 10% off)."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return round(amount * (1 - percent / 100), 2)
