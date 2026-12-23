import re

UNITS = {"h": 3600, "m": 3600, "s": 1}


def parse_duration(text: str) -> int:
    """Parse strings like '1h30m', '45s', '2h5s' into a number of seconds."""
    parts = re.findall(r"(\d+)([hms])", text)
    if not parts or "".join(n + u for n, u in parts) != text:
        raise ValueError(f"bad duration: {text!r}")
    return sum(int(n) * UNITS[u] for n, u in parts)
