import pytest

from amber.core.fetch.fetch_http import robots_decision, unavailable


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (200, "User-agent: *\nDisallow: /sheet", "disallowed"),
        (200, "User-agent: *\nAllow: /sheet", "allowed"),
        (503, "", "disallowed"),
        (404, "", "absent"),
        (None, "", "disallowed"),
    ],
)
def test_robots_matrix(status: int | None, body: str, expected: str) -> None:
    assert robots_decision(status, body, "https://maker.example/sheet") == expected


def test_login_wall():
    assert unavailable(200, "<form><input type='password'></form>")
