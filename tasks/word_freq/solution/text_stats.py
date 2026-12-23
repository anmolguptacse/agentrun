import re
from collections import Counter


def word_freq(text: str) -> dict[str, int]:
    """Count words case-insensitively, ignoring punctuation."""
    return dict(Counter(re.findall(r"[a-z0-9']+", text.lower())))
