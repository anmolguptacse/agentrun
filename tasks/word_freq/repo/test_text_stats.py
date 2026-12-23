from text_stats import word_freq


def test_simple():
    assert word_freq("a b a") == {"a": 2, "b": 1}


def test_case_insensitive():
    assert word_freq("The the THE") == {"the": 3}


def test_punctuation_ignored():
    assert word_freq("Hello, world! Hello.") == {"hello": 2, "world": 1}


def test_empty():
    assert word_freq("") == {}
