from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from amber.generator.seed import derive_seed, rng, seed_findings


class _ToyPayload(BaseModel):
    amount: int
    currency: str


def _finding(type_: str = "toy.price", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "finding_id": "F-SYN-1",
        "subject_key": "vendor:SYN-1",
        "type": type_,
        "statement": "SYN-Vendor quotes 100 USD.",
        "severity": "info",
        "confidence": {
            "band": "high",
            "kind": "extraction",
            "calibration": "uncalibrated",
            "method": "seeded",
        },
        "evidence_ids": ["E-SYN-1"],
        "payload": {"amount": 100, "currency": "USD"} if payload is None else payload,
    }


def test_rng_is_deterministic_per_seed_and_label() -> None:
    a = [rng(7, "names", "vendor").random() for _ in range(3)]
    b = [rng(7, "names", "vendor").random() for _ in range(3)]
    assert a == b
    assert rng(7, "names", "vendor").random() != rng(8, "names", "vendor").random()
    assert rng(7, "names", "vendor").random() != rng(7, "names", "product").random()


def test_rng_labels_are_not_ambiguous_under_concatenation() -> None:
    assert derive_seed(1, "ab", "c") != derive_seed(1, "a", "bc")
    assert derive_seed(1) != derive_seed(1, "")


def test_rng_does_not_touch_the_global_rng() -> None:
    import random

    random.seed(123)
    expected = random.random()
    random.seed(123)
    rng(5, "x").random()
    assert random.random() == expected


def test_seed_findings_validates_contract_and_payload() -> None:
    [finding] = seed_findings([_finding()], {"toy.price": _ToyPayload})
    assert finding.type == "toy.price"
    assert finding.payload == {"amount": 100, "currency": "USD"}


def test_seed_findings_rejects_payload_that_fails_producer_model() -> None:
    with pytest.raises(ValidationError):
        seed_findings([_finding(payload={"amount": "lots"})], {"toy.price": _ToyPayload})


def test_seed_findings_rejects_unknown_type() -> None:
    with pytest.raises(ValueError, match=r"toy\.other"):
        seed_findings([_finding("toy.other")], {"toy.price": _ToyPayload})


def test_seed_findings_rejects_invalid_finding() -> None:
    bad = _finding()
    del bad["evidence_ids"]
    with pytest.raises(ValidationError):
        seed_findings([bad], {"toy.price": _ToyPayload})


def test_seed_findings_empty() -> None:
    assert seed_findings([], {}) == []
