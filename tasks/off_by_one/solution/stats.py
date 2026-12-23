def moving_average(values: list[float], window: int) -> list[float]:
    """Return the average of every consecutive `window`-sized slice of `values`.

    moving_average([1, 2, 3, 4], 2) -> [1.5, 2.5, 3.5]
    """
    if window <= 0:
        raise ValueError("window must be positive")
    result = []
    for i in range(len(values) - window + 1):
        chunk = values[i : i + window]
        result.append(sum(chunk) / window)
    return result
