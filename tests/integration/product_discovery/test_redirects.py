import pytest

from amber.core.fetch.fetch_http import redirect_target


@pytest.mark.parametrize(
    ("target", "count", "expected"),
    [
        ("/sheet", 2, "https://maker.example/sheet"),
        ("https://cdn.maker.example/sheet", 0, "https://cdn.maker.example/sheet"),
        ("https://other.example/sheet", 0, None),
        ("/sheet", 3, None),
    ],
)
def test_redirects(target: str, count: int, expected: str | None) -> None:
    assert redirect_target("https://maker.example/first", target, count) == expected
