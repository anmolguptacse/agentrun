def find(sorted_items: list[int], target: int) -> int:
    """Return the index of target in sorted_items, or -1 if absent (binary search)."""
    lo, hi = 0, len(sorted_items) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if sorted_items[mid] == target:
            return mid
        if sorted_items[mid] < target:
            lo = mid + 1
        else:
            hi = mid
    return -1
