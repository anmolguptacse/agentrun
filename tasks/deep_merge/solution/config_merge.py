def deep_merge(base: dict, override: dict) -> dict:
    """Return a new dict: `override` merged into `base`, recursing into nested dicts."""
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result
