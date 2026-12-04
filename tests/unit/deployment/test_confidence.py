"""Confidence bands and methods (DOC3-private_deployment §P.2.5 note 3, §P.6 T-5)."""

from __future__ import annotations

import pytest

from amber.core.contract.tasks.deployment import PAYLOAD_MODELS
from amber.deployment.confidence import (
    METHOD_BY_TYPE,
    band_cuts,
    confidence_for,
    method_for,
    parity_band,
)
from amber.deployment.config import load_rulepack
from tests.unit.deployment.dp_helpers import CONFIG


def test_every_type_has_a_method() -> None:
    assert set(METHOD_BY_TYPE) == set(PAYLOAD_MODELS)


@pytest.mark.parametrize("type_", sorted(set(METHOD_BY_TYPE) - {"parity_metric", "parity_gap"}))
def test_deterministic_types_are_high(type_: str) -> None:
    c = confidence_for(type_, check_id="RT-01")
    assert (c.band, c.kind, c.calibration, c.value) == ("high", "extraction", "uncalibrated", None)


@pytest.mark.parametrize(
    ("check_id", "method"),
    [
        ("RT-02", "probe_in_container"),
        ("RT-03", "probe_in_container"),
        ("RT-10", "capture_summary_parse"),
        ("RT-01", "config_parse"),
        ("RT-11", "config_parse"),
    ],
)
def test_posture_method_by_check(check_id: str, method: str) -> None:
    assert method_for("runtime_posture_check", check_id=check_id) == method


def test_posture_needs_check_id() -> None:
    with pytest.raises(ValueError, match="check_id"):
        method_for("runtime_posture_check")


@pytest.mark.parametrize(
    ("n", "band"),
    [
        (0, "low"),
        (1, "low"),
        (19, "low"),
        (20, "medium"),
        (99, "medium"),
        (100, "high"),
        (5000, "high"),
    ],
)
def test_parity_band_boundaries(n: int, band: str) -> None:
    assert parity_band(n, (20, 100)) == band
    assert confidence_for("parity_gap", n_items=n, cuts=(20, 100)).band == band


def test_parity_needs_inputs() -> None:
    with pytest.raises(ValueError, match="band cuts"):
        confidence_for("parity_metric", n_items=50)
    with pytest.raises(ValueError, match="band cuts"):
        confidence_for("parity_metric", cuts=(20, 100))


def test_band_cuts_from_the_shipped_rulepack() -> None:
    assert band_cuts(load_rulepack(CONFIG / "rulepacks" / "deployment.yaml")) == (20, 100)
