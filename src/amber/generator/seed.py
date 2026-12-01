"""Seeded randomness and seeded producer findings (DOC3-overall §3.11, DOC3-reviewer §P.10).

Every random draw in the generator comes from `rng(seed, *labels)`: one independent stream per
label path, derived by sha256, so adding a draw under one label never shifts another label's
values. Never the global RNG, never the clock.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from amber.core.contract.finding import Finding

__all__ = ["derive_seed", "rng", "seed_findings"]


def derive_seed(seed: int, *labels: str) -> int:
    """A 64-bit seed for `(seed, *labels)`; labels are JSON-encoded, so they never run together."""
    key = json.dumps([seed, *labels], separators=(",", ":"), ensure_ascii=False).encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big")


def rng(seed: int, *labels: str) -> random.Random:
    """An independent `random.Random` for this seed and label path."""
    return random.Random(derive_seed(seed, *labels))


def seed_findings(
    findings: Sequence[Mapping[str, Any]], payload_models: Mapping[str, type[BaseModel]]
) -> list[Finding]:
    """Validate seeded findings against the contract and each payload against its producer model.

    `payload_models` is the producer's own `PAYLOAD_MODELS`, so a seeded case cannot drift from
    the producer's finished contract. Raises `ValueError` for a type the producer does not
    declare and pydantic's `ValidationError` for a finding or payload that does not validate.
    """
    out: list[Finding] = []
    for raw in findings:
        finding = Finding.model_validate(dict(raw))
        model = payload_models.get(finding.type)
        if model is None:
            raise ValueError(
                f"finding {finding.finding_id!r}: type {finding.type!r} has no producer payload "
                f"model (known: {sorted(payload_models)})"
            )
        model.model_validate(finding.payload)
        out.append(finding)
    return out
