def is_sorted(values: list) -> bool:
    """True if values are in non-decreasing order (duplicates allowed)."""
    return all(values[i] <= values[i + 1] for i in range(len(values) - 1))
