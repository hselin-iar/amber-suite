"""Track B headline metric aggregation across eval runs (DOC3 §P.10; FCR, UAD, DE-1..4)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from amber.eval.stats import RateCI, wilson_ci

__all__ = [
    "TrackBHeadlines",
    "collect_headlines",
    "record_case_headlines",
    "reset_headlines",
]


@dataclass(frozen=True)
class CaseMetricCounts:
    specialist: str
    case_id: str
    counts: dict[str, tuple[int, int]] = field(default_factory=dict[str, tuple[int, int]])


_RECORDED: dict[tuple[str, str], CaseMetricCounts] = {}


def reset_headlines() -> None:
    """Clear recorded in-process per-case headline counts."""
    _RECORDED.clear()


def record_case_headlines(
    specialist: str,
    case_id: str,
    metrics: Mapping[str, RateCI],
) -> None:
    """Store `(k, n)` counts computed by `score_case` during an eval run."""
    _RECORDED[(specialist, case_id)] = CaseMetricCounts(
        specialist=specialist,
        case_id=case_id,
        counts={name: (ci.k, ci.n) for name, ci in metrics.items()},
    )


@dataclass(frozen=True)
class TrackBHeadlines:
    compliance: dict[str, RateCI]
    schedule_risk: dict[str, RateCI]
    bid_leveling: dict[str, RateCI]

    def as_dict(self) -> dict[str, dict[str, dict[str, Any]]]:
        return {
            "spec_submittal_compliance": {k: v.model_dump() for k, v in self.compliance.items()},
            "schedule_delivery_risk": {k: v.model_dump() for k, v in self.schedule_risk.items()},
            "bid_leveling": {k: v.model_dump() for k, v in self.bid_leveling.items()},
        }


def _aggregate(
    entries: Sequence[CaseMetricCounts], metric_names: Sequence[str]
) -> dict[str, RateCI]:
    out: dict[str, RateCI] = {}
    for name in metric_names:
        k_sum = sum(e.counts.get(name, (0, 0))[0] for e in entries)
        n_sum = sum(e.counts.get(name, (0, 0))[1] for e in entries)
        out[name] = wilson_ci(k_sum, n_sum, zero_rule_of_three=True)
    return out


def collect_headlines(case_ids: Sequence[str] | None = None) -> TrackBHeadlines:
    """Aggregate recorded Wilson-CI headline metrics from the latest `score_case` evaluations."""
    wanted = set(case_ids) if case_ids is not None else None
    by_sp: dict[str, list[CaseMetricCounts]] = {}
    for (sp, cid), rec in sorted(_RECORDED.items()):
        if wanted is None or cid in wanted:
            by_sp.setdefault(sp, []).append(rec)

    return TrackBHeadlines(
        compliance=_aggregate(
            by_sp.get("spec_submittal_compliance", ()),
            (
                "false_compliant_rate_all",
                "false_compliant_rate_safety",
                "undisclosed_as_declared_rate",
            ),
        ),
        schedule_risk=_aggregate(
            by_sp.get("schedule_delivery_risk", ()),
            ("false_on_time_rate", "false_certainty_rate", "class_accuracy"),
        ),
        bid_leveling=_aggregate(
            by_sp.get("bid_leveling", ()),
            (
                "de1_false_recommendation_rate",
                "de2_missed_blocking_rate",
                "de3_invented_plug_rate",
                "de4_price_leak_rate",
            ),
        ),
    )
