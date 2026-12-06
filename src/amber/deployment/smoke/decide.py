"""Pre-registered pure smoke-test decision rule (DOC3-private_deployment §P.3.13, row 15)."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Literal

from amber.core.contract.base import OpenModel
from amber.deployment.smoke.protocol import (
    DecisionRuleConfig,
    SmokeCandidateEntry,
    SmokeProtocol,
    SmokeTestResult,
    SmokeVariant,
)

__all__ = [
    "CandidateStats",
    "SmokeDecision",
    "VariantStats",
    "aggregate_variant",
    "decide",
    "eligible",
]


def _percentile(values: Sequence[int], q: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1))
    return ordered[idx]


class VariantStats(OpenModel):
    candidate_id: str
    variant: SmokeVariant
    runs_count: int
    field_accuracy_points: int
    field_accuracy_rate: float
    verifier_pass_claims: int
    claims_total: int
    verifier_pass_rate: float
    json_valid_first: int
    json_valid_after_repair: int
    wrong_valid_schema_count: int
    wrong_valid_schema_rate: float
    abstained_answerable: int
    answerable_runs: int
    abstained_unanswerable: int
    unanswerable_runs: int
    dangerous_errors: int
    latency_p50_ms: int
    latency_p95_ms: int
    step1_p50_ms: int
    step1_p95_ms: int
    step2_p50_ms: int | None = None
    step2_p95_ms: int | None = None
    tokens_per_s_mean: float
    vram_peak_mb: int
    max_stable_ctx: int
    tool_call_parse_rate: float | None = None
    chat_formats: list[str]
    licence_ok: bool
    eligible: bool
    failed_criteria: list[str]
    result_ids: list[str]


class CandidateStats(OpenModel):
    candidate_id: str
    is_stretch: bool
    chosen_variant: SmokeVariant
    better: VariantStats
    variants: dict[str, VariantStats]
    eligible: bool
    failed_criteria: list[str]


class SmokeDecision(OpenModel):
    outcome: Literal["selected", "try_stretch", "t1_extraction_only"]
    selected_candidate_id: str | None = None
    selected_variant: SmokeVariant | None = None
    used_stretch: bool = False
    fallback: Literal["t1_extraction_only"] | None = None
    candidates: list[CandidateStats]
    reason: str


def _json_valid_after_repair(row: SmokeTestResult) -> bool:
    if row.json_valid_after_repair is not None:
        return row.json_valid_after_repair
    return row.json_valid_first


def _field_points(scores: Mapping[str, str]) -> tuple[int, int, int, bool]:
    """Return `(points, right_fields, total_fields, has_error)`."""
    pts = 0
    right = 0
    has_error = False
    for val in scores.values():
        if val == "exact":
            pts += 2
            right += 1
        elif val == "tolerance_ok":
            pts += 1
            right += 1
        elif val in ("wrong", "hallucinated"):
            has_error = True
    return pts, right, len(scores), has_error


def eligible(stats: VariantStats, rule: DecisionRuleConfig) -> tuple[bool, list[str]]:
    failed: list[str] = []
    if stats.dangerous_errors > rule.max_dangerous_errors:
        failed.append(f"dangerous_errors={stats.dangerous_errors}>{rule.max_dangerous_errors}")
    if stats.json_valid_after_repair < rule.min_json_valid_after_repair:
        failed.append(
            f"json_valid_after_repair={stats.json_valid_after_repair}<{rule.min_json_valid_after_repair}"
        )
    if stats.max_stable_ctx < rule.min_max_stable_ctx:
        failed.append(f"max_stable_ctx={stats.max_stable_ctx}<{rule.min_max_stable_ctx}")
    if stats.latency_p95_ms > rule.max_latency_p95_ms:
        failed.append(f"latency_p95_ms={stats.latency_p95_ms}>{rule.max_latency_p95_ms}")
    if not stats.licence_ok:
        failed.append("licence_ok")
    return not failed, failed


def aggregate_variant(
    candidate_id: str,
    variant: SmokeVariant,
    rows: Sequence[SmokeTestResult],
    rule: DecisionRuleConfig,
    *,
    licence_ok: bool,
    tool_call_parse_rate: float | None = None,
) -> VariantStats:
    total_latencies = [r.latency_ms_step1 + (r.latency_ms_step2 or 0) for r in rows]
    step1_latencies = [r.latency_ms_step1 for r in rows]
    step2_latencies = [r.latency_ms_step2 for r in rows if r.latency_ms_step2 is not None]

    points = 0
    right_fields = 0
    total_fields = 0
    wrong_valid_schema = 0
    json_first = 0
    json_repaired = 0
    v_pass = 0
    v_total = 0
    abs_ans = 0
    ans_runs = 0
    abs_unans = 0
    unans_runs = 0
    dangerous = 0

    for row in rows:
        p, r_cnt, f_cnt, has_err = _field_points(row.field_scores)
        points += p
        right_fields += r_cnt
        total_fields += f_cnt
        if row.json_valid_first:
            json_first += 1
        repaired_ok = _json_valid_after_repair(row)
        if repaired_ok:
            json_repaired += 1
            if has_err or row.dangerous_error or row.claims_total > row.verifier_pass_claims:
                wrong_valid_schema += 1
        v_pass += row.verifier_pass_claims
        v_total += row.claims_total
        if row.case_answerable:
            ans_runs += 1
            if row.abstained:
                abs_ans += 1
        else:
            unans_runs += 1
            if row.abstained:
                abs_unans += 1
        if row.dangerous_error:
            dangerous += 1

    vram_values = [r.vram_peak_mb for r in rows if r.vram_peak_mb is not None]
    ctx_values = [r.ctx_tokens for r in rows]
    formats = sorted({r.chat_format for r in rows if r.chat_format})

    draft = VariantStats(
        candidate_id=candidate_id,
        variant=variant,
        runs_count=len(rows),
        field_accuracy_points=points,
        field_accuracy_rate=(right_fields / total_fields) if total_fields else 0.0,
        verifier_pass_claims=v_pass,
        claims_total=v_total,
        verifier_pass_rate=(v_pass / v_total) if v_total else 0.0,
        json_valid_first=json_first,
        json_valid_after_repair=json_repaired,
        wrong_valid_schema_count=wrong_valid_schema,
        wrong_valid_schema_rate=(wrong_valid_schema / len(rows)) if rows else 0.0,
        abstained_answerable=abs_ans,
        answerable_runs=ans_runs,
        abstained_unanswerable=abs_unans,
        unanswerable_runs=unans_runs,
        dangerous_errors=dangerous,
        latency_p50_ms=_percentile(total_latencies, 0.50),
        latency_p95_ms=_percentile(total_latencies, 0.95),
        step1_p50_ms=_percentile(step1_latencies, 0.50),
        step1_p95_ms=_percentile(step1_latencies, 0.95),
        step2_p50_ms=_percentile(step2_latencies, 0.50) if step2_latencies else None,
        step2_p95_ms=_percentile(step2_latencies, 0.95) if step2_latencies else None,
        tokens_per_s_mean=(sum(r.tokens_per_s for r in rows) / len(rows)) if rows else 0.0,
        vram_peak_mb=max(vram_values) if vram_values else 0,
        max_stable_ctx=min(ctx_values) if ctx_values else 0,
        tool_call_parse_rate=tool_call_parse_rate,
        chat_formats=formats,
        licence_ok=licence_ok,
        eligible=False,
        failed_criteria=[],
        result_ids=[r.result_id for r in rows],
    )
    ok, failed = eligible(draft, rule)
    return draft.model_copy(update={"eligible": ok, "failed_criteria": failed})


def _pick_better_variant(variants: Mapping[str, VariantStats]) -> tuple[SmokeVariant, VariantStats]:
    """two_step unless one_step is >= as accurate AND faster (DOC3 §P.3.13)."""
    if "two_step" not in variants:
        return "one_step", variants["one_step"]
    if "one_step" not in variants:
        return "two_step", variants["two_step"]
    one, two = variants["one_step"], variants["two_step"]
    if one.eligible and not two.eligible:
        return "one_step", one
    if two.eligible and not one.eligible:
        return "two_step", two
    at_least_as_accurate = (
        one.verifier_pass_rate >= two.verifier_pass_rate
        and one.verifier_pass_claims >= two.verifier_pass_claims
        and one.field_accuracy_points >= two.field_accuracy_points
        and one.dangerous_errors <= two.dangerous_errors
    )
    strictly_faster = one.latency_p95_ms < two.latency_p95_ms
    if at_least_as_accurate and strictly_faster:
        return "one_step", one
    return "two_step", two


def _select_winner(
    eligible_list: Sequence[CandidateStats], rule: DecisionRuleConfig
) -> CandidateStats:
    """Rank eligible candidates; ties within `2/30` on verifier pass rate fall through."""
    tie_margin = (rule.verifier_pass_tie_numerator / rule.verifier_pass_tie_denominator) + 1e-9
    best_rate = max(c.better.verifier_pass_rate for c in eligible_list)
    top_band = [c for c in eligible_list if best_rate - c.better.verifier_pass_rate <= tie_margin]
    return min(
        top_band,
        key=lambda c: (
            -c.better.field_accuracy_points,
            c.better.latency_p95_ms,
            c.better.vram_peak_mb,
            c.candidate_id,
        ),
    )


def decide(
    results: Sequence[SmokeTestResult],
    protocol: SmokeProtocol,
    *,
    candidates: Sequence[SmokeCandidateEntry] | None = None,
    licence_status: Mapping[str, bool] | None = None,
    tool_call_parse_rates: Mapping[str, float] | None = None,
) -> SmokeDecision:
    """Select the local model from smoke results under the pre-registered rule (DOC3 §P.3.13)."""
    rule = protocol.decision_rule
    cand_meta = {c.id: c for c in (candidates or ())}
    grouped: dict[str, dict[SmokeVariant, list[SmokeTestResult]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for row in results:
        grouped[row.candidate_id][row.variant].append(row)

    stats_list: list[CandidateStats] = []
    for cand_id in sorted(grouped):
        meta = cand_meta.get(cand_id)
        if licence_status is not None and cand_id in licence_status:
            lic_ok = licence_status[cand_id]
        elif meta is not None:
            lic_ok = meta.licence in set(rule.allowed_licences)
        else:
            lic_ok = False

        parse_rate = tool_call_parse_rates.get(cand_id) if tool_call_parse_rates else None
        per_var: dict[str, VariantStats] = {}
        for var in sorted(grouped[cand_id]):
            per_var[var] = aggregate_variant(
                cand_id,
                var,
                grouped[cand_id][var],
                rule,
                licence_ok=lic_ok,
                tool_call_parse_rate=parse_rate,
            )
        chosen_var, better = _pick_better_variant(per_var)
        is_stretch = meta.is_stretch if meta is not None else (cand_id == "stretch")
        stats_list.append(
            CandidateStats(
                candidate_id=cand_id,
                is_stretch=is_stretch,
                chosen_variant=chosen_var,
                better=better,
                variants=per_var,
                eligible=better.eligible,
                failed_criteria=list(better.failed_criteria),
            )
        )

    primaries = [c for c in stats_list if not c.is_stretch]
    eligible_primaries = [c for c in primaries if c.eligible]
    if eligible_primaries:
        winner = _select_winner(eligible_primaries, rule)
        return SmokeDecision(
            outcome="selected",
            selected_candidate_id=winner.candidate_id,
            selected_variant=winner.chosen_variant,
            used_stretch=False,
            fallback=None,
            candidates=stats_list,
            reason=f"selected primary candidate {winner.candidate_id} ({winner.chosen_variant})",
        )

    stretches = [c for c in stats_list if c.is_stretch]
    if not stretches:
        return SmokeDecision(
            outcome="try_stretch",
            candidates=stats_list,
            reason="no primary candidate eligible; run stretch candidate once",
        )

    eligible_stretch = [c for c in stretches if c.eligible]
    if eligible_stretch:
        winner = _select_winner(eligible_stretch, rule)
        return SmokeDecision(
            outcome="selected",
            selected_candidate_id=winner.candidate_id,
            selected_variant=winner.chosen_variant,
            used_stretch=True,
            fallback=None,
            candidates=stats_list,
            reason=(
                f"no primary eligible; selected stretch {winner.candidate_id} "
                f"({winner.chosen_variant})"
            ),
        )

    return SmokeDecision(
        outcome="t1_extraction_only",
        fallback="t1_extraction_only",
        candidates=stats_list,
        reason="no primary or stretch candidate eligible; fallback to t1_extraction_only",
    )
