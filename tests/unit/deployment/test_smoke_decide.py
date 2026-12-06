"""`decide(results, protocol) -> SmokeDecision` truth table and metrics (DOC3 §P.3.13, row 15)."""

from __future__ import annotations

from typing import Any

import pytest

from amber.deployment.smoke.decide import CandidateStats, SmokeDecision, decide
from amber.deployment.smoke.protocol import (
    PROTOCOL_PATH,
    SmokeProtocol,
    SmokeTestResult,
    load_protocol,
)


def _rows(
    candidate_id: str,
    variant: str = "two_step",
    *,
    count: int = 30,
    dangerous_errors: int = 0,
    json_first_ok: int = 30,
    json_repair_ok: int = 30,
    verifier_pass_total: int = 30,
    claims_per_run: int = 1,
    exact_fields: int = 1,
    tolerance_fields: int = 0,
    wrong_fields: int = 0,
    p95_ms: int = 20_000,
    latency_ms: int = 10_000,
    vram_peak_mb: int = 7_500,
    ctx_tokens: int = 16_384,
    protocol_hash: str = "sha256:" + "a" * 64,
) -> list[SmokeTestResult]:
    import math

    out: list[SmokeTestResult] = []
    p95_idx = max(0, min(count - 1, math.ceil(0.95 * count) - 1))
    n_p95 = count - p95_idx
    step2 = 2_000 if variant == "two_step" else None
    step1_base = max(100, latency_ms - (step2 or 0))
    step1_high = max(100, p95_ms - (step2 or 0))
    pass_remaining = verifier_pass_total
    for i in range(count):
        repeat = (i // 10) + 1
        case_idx = (i % 10) + 1
        case_answerable = case_idx <= 8
        high = i >= count - n_p95
        v_pass = min(claims_per_run, max(0, pass_remaining))
        pass_remaining -= v_pass
        scores: dict[str, str] = {}
        if wrong_fields > 0 and i < wrong_fields:
            scores["f1"] = "wrong"
        elif tolerance_fields > 0 and i < tolerance_fields:
            scores["f1"] = "tolerance_ok"
        elif exact_fields >= 1:
            for fj in range(exact_fields):
                scores[f"f_{fj}"] = "exact"
        else:
            scores["f1"] = "omitted"
        out.append(
            SmokeTestResult(
                result_id=f"{candidate_id}-{variant}-{i}",
                protocol_hash=protocol_hash,
                candidate_id=candidate_id,
                variant=variant,  # type: ignore[arg-type]
                repeat=repeat,
                hw_id="hw-syn-12gb",
                case_id=f"SMK-{case_idx:02d}",
                case_answerable=case_answerable,
                field_scores=scores,  # type: ignore[arg-type]
                json_valid_first=i < json_first_ok,
                json_valid_after_repair=(i < json_repair_ok)
                if variant == "two_step" or i >= json_first_ok
                else True,
                verifier_pass_claims=v_pass,
                claims_total=claims_per_run,
                abstained=not case_answerable,
                dangerous_error=i < dangerous_errors,
                latency_ms_step1=step1_high if high else step1_base,
                latency_ms_step2=step2,
                prompt_tokens=1500,
                completion_tokens=200,
                tokens_per_s=45.0,
                vram_peak_mb=vram_peak_mb,
                ctx_tokens=ctx_tokens,
                chat_format="llama3",
            )
        )
    return out


def _protocol() -> SmokeProtocol:
    proto, _ = load_protocol(PROTOCOL_PATH)
    return proto


def test_single_eligible_candidate_selected_two_step_default() -> None:
    proto = _protocol()
    results = _rows("C1-12gb", "one_step", p95_ms=25_000) + _rows(
        "C1-12gb", "two_step", p95_ms=25_000
    )
    decision: SmokeDecision = decide(results, proto, licence_status={"C1-12gb": True})
    assert decision.outcome == "selected"
    assert decision.selected_candidate_id == "C1-12gb"
    assert decision.selected_variant == "two_step"
    assert decision.used_stretch is False
    assert decision.fallback is None


def test_one_step_picked_only_when_at_least_as_accurate_and_strictly_faster() -> None:
    proto = _protocol()
    # Case 1: one_step is faster AND >= accurate -> one_step selected
    faster_equal = _rows("C1-12gb", "one_step", p95_ms=15_000, verifier_pass_total=28) + _rows(
        "C1-12gb", "two_step", p95_ms=30_000, verifier_pass_total=28
    )
    d1 = decide(faster_equal, proto, licence_status={"C1-12gb": True})
    assert d1.selected_variant == "one_step"

    # Case 2: one_step is faster BUT strictly less accurate -> stays two_step
    faster_worse = _rows("C1-12gb", "one_step", p95_ms=15_000, verifier_pass_total=26) + _rows(
        "C1-12gb", "two_step", p95_ms=30_000, verifier_pass_total=28
    )
    d2 = decide(faster_worse, proto, licence_status={"C1-12gb": True})
    assert d2.selected_variant == "two_step"

    # Case 3: one_step is equally accurate AND NOT faster (same p95) -> stays two_step
    same_speed = _rows("C1-12gb", "one_step", p95_ms=30_000, verifier_pass_total=28) + _rows(
        "C1-12gb", "two_step", p95_ms=30_000, verifier_pass_total=28
    )
    d3 = decide(same_speed, proto, licence_status={"C1-12gb": True})
    assert d3.selected_variant == "two_step"


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"dangerous_errors": 1}, "dangerous_errors"),
        ({"json_first_ok": 28, "json_repair_ok": 28}, "json_valid_after_repair"),
        ({"ctx_tokens": 8192}, "max_stable_ctx"),
        ({"p95_ms": 90_001}, "latency_p95_ms"),
    ],
)
def test_eligibility_gates_fail_closed(kwargs: dict[str, Any], reason: str) -> None:
    proto = _protocol()
    rows = _rows("C1-12gb", "two_step", **kwargs)
    d = decide(rows, proto, licence_status={"C1-12gb": True})
    assert d.outcome == "try_stretch"
    assert d.selected_candidate_id is None
    stats: CandidateStats = next(c for c in d.candidates if c.candidate_id == "C1-12gb")
    assert stats.eligible is False
    assert any(reason in crit for crit in stats.failed_criteria)


def test_ineligible_when_licence_not_ok() -> None:
    proto = _protocol()
    rows = _rows("C1-12gb", "two_step")
    d = decide(rows, proto, licence_status={"C1-12gb": False})
    assert d.outcome == "try_stretch"
    stats = d.candidates[0]
    assert stats.eligible is False
    assert "licence_ok" in stats.failed_criteria


def test_boundary_eligibility_passes_at_exact_thresholds() -> None:
    proto = _protocol()
    rows = _rows(
        "C1-12gb",
        "two_step",
        dangerous_errors=0,
        json_first_ok=29,
        json_repair_ok=29,
        ctx_tokens=16_384,
        p95_ms=90_000,
        latency_ms=40_000,
    )
    d = decide(rows, proto, licence_status={"C1-12gb": True})
    assert d.outcome == "selected"
    assert d.selected_candidate_id == "C1-12gb"


def test_ranking_verifier_pass_rate_outside_tie_band_wins() -> None:
    proto = _protocol()
    # C1 has 30/30 verifier pass; C2 has 27/30 (diff 3/30 > 2/30), even with better accuracy & speed
    r_c1 = _rows(
        "C1-12gb", verifier_pass_total=30, exact_fields=1, p95_ms=60_000, vram_peak_mb=9_500
    )
    r_c2 = _rows(
        "C2-12gb", verifier_pass_total=27, exact_fields=5, p95_ms=10_000, vram_peak_mb=5_000
    )
    d = decide(r_c1 + r_c2, proto, licence_status={"C1-12gb": True, "C2-12gb": True})
    assert d.selected_candidate_id == "C1-12gb"


def test_ranking_tie_within_2_of_30_falls_through_to_accuracy_then_latency_then_vram() -> None:
    proto = _protocol()
    # 1) Pass rate 29/30 vs 28/30 (within 2/30) -> higher field_accuracy_points wins (C2)
    r_c1 = _rows(
        "C1-12gb", verifier_pass_total=29, exact_fields=1, p95_ms=10_000, vram_peak_mb=5_000
    )
    r_c2 = _rows(
        "C2-12gb", verifier_pass_total=28, exact_fields=3, p95_ms=50_000, vram_peak_mb=9_000
    )
    d1 = decide(r_c1 + r_c2, proto, licence_status={"C1-12gb": True, "C2-12gb": True})
    assert d1.selected_candidate_id == "C2-12gb"

    # 2) Same pass band & accuracy -> lower p95 latency wins (C3b)
    r_a = _rows(
        "C1-12gb", verifier_pass_total=29, exact_fields=2, p95_ms=35_000, vram_peak_mb=5_000
    )
    r_b = _rows(
        "C3b-12gb", verifier_pass_total=28, exact_fields=2, p95_ms=20_000, vram_peak_mb=9_000
    )
    d2 = decide(r_a + r_b, proto, licence_status={"C1-12gb": True, "C3b-12gb": True})
    assert d2.selected_candidate_id == "C3b-12gb"

    # 3) Same pass band, accuracy, and latency -> smaller VRAM peak wins (C1)
    r_v1 = _rows(
        "C1-12gb", verifier_pass_total=29, exact_fields=2, p95_ms=20_000, vram_peak_mb=6_500
    )
    r_v2 = _rows(
        "C2-12gb", verifier_pass_total=28, exact_fields=2, p95_ms=20_000, vram_peak_mb=8_200
    )
    d3 = decide(r_v1 + r_v2, proto, licence_status={"C1-12gb": True, "C2-12gb": True})
    assert d3.selected_candidate_id == "C1-12gb"


def test_stretch_and_t1_fallback_flow() -> None:
    proto = _protocol()
    bad_primaries = _rows("C1-12gb", dangerous_errors=1) + _rows("C2-12gb", ctx_tokens=8192)
    # No stretch yet -> try_stretch
    d_try = decide(bad_primaries, proto, licence_status={"C1-12gb": True, "C2-12gb": True})
    assert d_try.outcome == "try_stretch"
    assert d_try.selected_candidate_id is None

    # Stretch runs and passes -> selected
    good_stretch = _rows("stretch", verifier_pass_total=29, vram_peak_mb=10_500)
    d_stretch = decide(
        bad_primaries + good_stretch,
        proto,
        licence_status={"C1-12gb": True, "C2-12gb": True, "stretch": True},
    )
    assert d_stretch.outcome == "selected"
    assert d_stretch.selected_candidate_id == "stretch"
    assert d_stretch.used_stretch is True
    assert d_stretch.fallback is None

    # Stretch runs and ALSO fails -> t1_extraction_only fallback
    bad_stretch = _rows("stretch", p95_ms=95_000)
    d_fallback = decide(
        bad_primaries + bad_stretch,
        proto,
        licence_status={"C1-12gb": True, "C2-12gb": True, "stretch": True},
    )
    assert d_fallback.outcome == "t1_extraction_only"
    assert d_fallback.selected_candidate_id is None
    assert d_fallback.fallback == "t1_extraction_only"
