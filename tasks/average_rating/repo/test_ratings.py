from ratings import average_rating


def test_whole_number():
    assert average_rating([4, 4]) == 4.0


def test_fractional():
    assert average_rating([4, 5]) == 4.5


def test_rounding():
    assert average_rating([1, 2, 2]) == 1.67


def test_empty():
    assert average_rating([]) == 0.0
