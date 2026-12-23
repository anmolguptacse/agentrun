def average_rating(ratings: list[int]) -> float:
    """Mean of the ratings rounded to 2 decimals; 0.0 for no ratings."""
    if not ratings:
        return 0.0
    return round(sum(ratings) // len(ratings), 2)
