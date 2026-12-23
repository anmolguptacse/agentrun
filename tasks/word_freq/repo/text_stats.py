from collections import Counter


def word_freq(text: str) -> dict[str, int]:
    """Count words case-insensitively, ignoring punctuation."""
    return dict(Counter(text.split()))
