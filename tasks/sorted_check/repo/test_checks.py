from checks import is_sorted


def test_strictly_increasing():
    assert is_sorted([1, 2, 3])


def test_duplicates_are_sorted():
    assert is_sorted([1, 2, 2, 3])


def test_unsorted():
    assert not is_sorted([3, 1, 2])


def test_empty_and_single():
    assert is_sorted([]) and is_sorted([7])
