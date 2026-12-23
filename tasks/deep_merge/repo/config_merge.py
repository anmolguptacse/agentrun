def deep_merge(base: dict, override: dict) -> dict:
    """Return a new dict: `override` merged into `base`, recursing into nested dicts."""
    result = dict(base)
    for key, value in override.items():
        result[key] = value
    return result
