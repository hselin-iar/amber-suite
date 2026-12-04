"""Envelope status precedence and summary templates (DOC3-private_deployment §P.3.9, §P.6 T-3)."""

from __future__ import annotations

import pytest

from amber.core.contract.base import Severity
from amber.core.contract.finding import Confidence, Finding
from amber.deployment.status import audit_summary, check_summary, decide_envelope_status


def _f(severity: Severity) -> Finding:
    return Finding(
        finding_id="F-SYN",
        subject_key="SK-SYN",
        type="egress_blocked",
        statement="SYN",
        severity=severity,
        confidence=Confidence(
            band="high",
            kind="extraction",
            calibration="uncalibrated",
            method="deterministic_log_count",
        ),
        evidence_ids=["E-SYN"],
    )


@pytest.mark.parametrize(
    ("severities", "refused", "incomplete", "expected"),
    [
        ([], False, (), "complete"),
        (["info", "review"], False, (), "complete"),  # review findings: the check finished
        (["review"], False, ("capture",), "partial"),
        (["blocking"], False, (), "blocked"),
        (["blocking"], False, ("capture",), "blocked"),  # blocked beats partial
        ([], True, (), "blocked"),
        ([], True, ("canary",), "blocked"),
    ],
)
def test_status_precedence(
    severities: list[Severity], refused: bool, incomplete: tuple[str, ...], expected: str
) -> None:
    findings = [_f(s) for s in severities]
    assert (
        decide_envelope_status(findings, refused=refused, incomplete_checks=incomplete) == expected
    )


def test_status_accepts_a_generator() -> None:
    assert decide_envelope_status(_f(s) for s in ("info", "blocking")) == "blocked"


def test_summaries() -> None:
    assert check_summary(0, 1) == "No violations found in the 1 checks run."
    assert check_summary(2, 9) == "2 blocking findings in 9 checks run."
    assert (
        audit_summary("COR-SYN-1", gated_calls=214, external=0, blocked=1, chain_ok=True)
        == "Run COR-SYN-1 made 214 gated calls; 0 external, 1 blocked. Log chain intact."
    )
    assert audit_summary(
        "COR-SYN-1", gated_calls=3, external=0, blocked=0, chain_ok=False, first_bad_seq=12
    ).endswith("Log chain BROKEN at seq 12.")
    assert audit_summary(
        "COR-SYN-1", gated_calls=3, external=0, blocked=0, chain_ok=False
    ).endswith("Log chain BROKEN.")
