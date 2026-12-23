from config_merge import deep_merge


def test_flat_override():
    assert deep_merge({"a": 1, "b": 2}, {"b": 3}) == {"a": 1, "b": 3}


def test_nested_merge_keeps_other_keys():
    base = {"db": {"host": "localhost", "port": 5432}}
    assert deep_merge(base, {"db": {"port": 6000}}) == {
        "db": {"host": "localhost", "port": 6000}
    }


def test_inputs_not_mutated():
    base = {"db": {"port": 1}}
    deep_merge(base, {"db": {"port": 2}})
    assert base == {"db": {"port": 1}}


def test_dict_replaces_scalar():
    assert deep_merge({"a": 1}, {"a": {"x": 1}}) == {"a": {"x": 1}}
