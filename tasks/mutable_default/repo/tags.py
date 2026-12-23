def add_tag(tag: str, tags: list[str] = []) -> list[str]:
    """Return a list containing the existing tags plus `tag` (no duplicates)."""
    if tag not in tags:
        tags.append(tag)
    return tags
