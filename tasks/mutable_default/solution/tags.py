def add_tag(tag: str, tags: list[str] | None = None) -> list[str]:
    """Return a list containing the existing tags plus `tag` (no duplicates)."""
    tags = list(tags) if tags is not None else []
    if tag not in tags:
        tags.append(tag)
    return tags
