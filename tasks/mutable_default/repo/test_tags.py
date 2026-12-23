from tags import add_tag


def test_fresh_calls_are_independent():
    assert add_tag("a") == ["a"]
    assert add_tag("b") == ["b"]


def test_existing_tags():
    assert add_tag("b", ["a"]) == ["a", "b"]


def test_no_duplicates():
    assert add_tag("a", ["a"]) == ["a"]


def test_input_not_mutated():
    original = ["x"]
    add_tag("y", original)
    assert original == ["x"]
