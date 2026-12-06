"""DCMA-01..14 and PC-01..08 rule evaluation (GAO wording: pass/flag/skipped, never fail)."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from amber.core.contract.tasks.schedule_risk import CheckResultCode
from amber.specialists.schedule_risk.config import (
    CheckRuleConfig,
    DcmaCatalogConfig,
    rulepack_value,
)
from amber.specialists.schedule_risk.ids import DCMA_IDS, PC_IDS
from amber.specialists.schedule_risk.models import CheckRecord, MetricResult, RuleOutcome

__all__ = ["evaluate_all_dcma", "evaluate_all_pc", "evaluate_check"]


def _is_flagged(metric: MetricResult, cfg: CheckRuleConfig) -> bool:
    if metric.skip_reason is not None or metric.value is None:
        return False
    if cfg.operator == "report_only":
        return False
    if cfg.operator == "structural":
        return metric.value > 0
    if cfg.operator == "proportional":
        return metric.value > (cfg.threshold or 0)
    if cfg.threshold is None:
        return False
    if cfg.operator == "gt":
        return metric.value > cfg.threshold
    if cfg.operator == "lt":
        return metric.value < cfg.threshold
    return False


def evaluate_check(
    finding_type: str,
    metric: MetricResult,
    cfg: CheckRuleConfig,
) -> RuleOutcome:
    """Evaluate one DCMA-NN or PC-NN metric against its configured threshold."""
    if metric.skip_reason is not None:
        result: CheckResultCode = "skipped"
        flagged = False
    else:
        flagged = _is_flagged(metric, cfg)
        result = "flag" if flagged else "pass"

    payload = {
        "check_id": metric.check_id,
        "metric_value": metric.value,
        "threshold": cfg.threshold,
        "flagged": flagged,
        "count": metric.count,
        "denominator": metric.denominator,
        "activity_refs": list(metric.refs[:20]),
        "activity_refs_cursor": None,
        "result": result,
        "skip_reason": metric.skip_reason,
    }
    return RuleOutcome(
        rule_id=metric.check_id,
        checks=(
            CheckRecord(
                check_id=metric.check_id,
                result="skipped" if result == "skipped" else "pass",
                location=metric.check_id,
                message=f"{metric.check_id} {result}",
            ),
        ),
        findings=((finding_type, payload),),
        metadata={"operands": list(metric.operands)},
    )


def evaluate_all_dcma(
    metrics: Mapping[str, MetricResult], dcma_cfg: DcmaCatalogConfig
) -> list[RuleOutcome]:
    return [evaluate_check("dcma_check", metrics[cid], dcma_cfg.dcma[cid]) for cid in DCMA_IDS]


def evaluate_all_pc(
    metrics: Mapping[str, MetricResult],
    dcma_cfg: DcmaCatalogConfig,
    rulepack: Mapping[str, Any] | None = None,
) -> list[RuleOutcome]:
    pc07_override: CheckRuleConfig | None = None
    if rulepack is not None and dcma_cfg.pc["PC-07"].threshold is None:
        val = rulepack_value(rulepack, "pc", "delivery_to_set_wd")
        if val is not None:
            pc07_override = dcma_cfg.pc["PC-07"].model_copy(update={"threshold": Decimal(str(val))})
    out: list[RuleOutcome] = []
    for cid in PC_IDS:
        cfg = pc07_override if cid == "PC-07" and pc07_override is not None else dcma_cfg.pc[cid]
        out.append(evaluate_check("procurement_check", metrics[cid], cfg))
    return out
