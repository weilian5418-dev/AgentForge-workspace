from alpha.add import add


def test_add_positive() -> None:
    assert add(2, 3) == 5
