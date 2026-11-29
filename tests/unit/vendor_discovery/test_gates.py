from dataclasses import fields
from decimal import Decimal

import pytest

from amber.specialists.vendor_discovery.rules import GateFacts, check_gates
from amber.specialists.vendor_discovery.rules.keep import (
    ReceiptSpan,
    apply_keep_rule,
    check_receipt,
    seal_receipt,
)


def test_each_hard_rule_has_an_independent_trigger() -> None:
    expected = {f"A3-H{number}" for number in range(1, 19)}
    effects: set[str] = set()
    for field in fields(GateFacts):
        (effect,) = check_gates(GateFacts(**{field.name: True}))
        effects.add(effect.rule_id)
    assert effects == expected
    assert check_gates(GateFacts(registry_absence=True))[0].finding == "registry_coverage_note"


@pytest.mark.parametrize("run_id", ["SYN-RUN", "SYN-OTHER-RUN"])
def test_keep_requires_a_matching_receipt(run_id: str) -> None:
    span = ReceiptSpan(
        "SYN-RUN",
        "SYN-RECEIPT",
        "syn://fixture/entity",
        "2026-11-29",
        "sha256:synthetic",
        "Synthetic Company",
    )
    key = b"synthetic-test-key"
    seal = seal_receipt(span, key)
    assert not check_receipt(span, seal, b"other-test-key", run_id=run_id)
    verdict = apply_keep_rule(
        seal_valid=check_receipt(span, seal, key, run_id=run_id),
        observed_source=True,
        directory_only=False,
        snippet_or_memory=False,
        name_score=Decimal(1),
        t_match=Decimal("0.92"),
    )
    assert verdict == ("keep" if run_id == span.run_id else "drop")
