import pytest

from amber.specialists.vendor_discovery.redirects import validate_split


def test_redirect_split_requires_an_exact_partition() -> None:
    assert validate_split({"SOS:1", "UEI:2"}, [["UEI:2"], ["SOS:1"]]) == (("SOS:1",), ("UEI:2",))
    with pytest.raises(ValueError, match="exactly once"):
        validate_split({"SOS:1", "UEI:2"}, [["SOS:1"], ["SOS:1"]])
