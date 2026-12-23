from search import find


def test_middle():
    assert find([1, 3, 5, 7, 9], 5) == 2


def test_first_and_last():
    assert find([1, 3, 5, 7, 9], 1) == 0
    assert find([1, 3, 5, 7, 9], 9) == 4


def test_single_element():
    assert find([4], 4) == 0


def test_absent():
    assert find([1, 3, 5], 4) == -1
    assert find([], 1) == -1
