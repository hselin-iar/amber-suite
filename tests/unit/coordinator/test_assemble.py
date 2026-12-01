"""Status precedence table (DOC3-overall §3.8): error > blocked > needs_human > partial >
abstained > complete; a package is complete only if every node is."""

from __future__ import annotations

from itertools import product

import pytest

from amber.core.contract.base import Status
from amber.core.coordinator.assemble import STATUS_PRECEDENCE, package_status

ORDER: list[Status] = ["error", "blocked", "needs_human", "partial", "abstained", "complete"]


def test_precedence_constant_is_the_documented_order() -> None:
    assert list(STATUS_PRECEDENCE) == ORDER


@pytest.mark.parametrize(("a", "b"), list(product(ORDER, ORDER)))
def test_pairwise_table(a: Status, b: Status) -> None:
    expected = ORDER[min(ORDER.index(a), ORDER.index(b))]
    assert package_status([a, b]) == expected
    assert package_status([b, a]) == expected


def test_complete_only_when_every_node_is_complete() -> None:
    assert package_status(["complete", "complete", "complete"]) == "complete"
    for other in ORDER[:-1]:
        assert package_status(["complete", other, "complete"]) == other


def test_a_package_has_at_least_one_status() -> None:
    with pytest.raises(ValueError, match="at least one"):
        package_status([])
