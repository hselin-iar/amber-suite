"""`deployment.compare_runs` building blocks (DOC3-private_deployment §P.3.8): sources, align,
metrics, bootstrap, tolerances, report. Pure code: zero model calls, no answer keys, no prices."""

from amber.deployment.compare.align import (
    AlignedItem,
    AlignKey,
    CaseAgg,
    align_by_subject_key,
    case_aggs,
    item_right,
    outcome_digest,
)
from amber.deployment.compare.bootstrap import bootstrap_cells, paired_cluster_delta, seed_for
from amber.deployment.compare.metrics import MetricCell, compute_metrics
from amber.deployment.compare.report import (
    build_report,
    disclosure,
    lint_disclosure,
    to_markdown,
    write_report,
)
from amber.deployment.compare.sources import CompareRefused, EvalRun, check_pair, load_eval_run
from amber.deployment.compare.tolerances import (
    Flags,
    Gap,
    ParityRules,
    evaluate_flags,
    parity_rules,
)

__all__ = [
    "AlignKey",
    "AlignedItem",
    "CaseAgg",
    "CompareRefused",
    "EvalRun",
    "Flags",
    "Gap",
    "MetricCell",
    "ParityRules",
    "align_by_subject_key",
    "bootstrap_cells",
    "build_report",
    "case_aggs",
    "check_pair",
    "compute_metrics",
    "disclosure",
    "evaluate_flags",
    "item_right",
    "lint_disclosure",
    "load_eval_run",
    "outcome_digest",
    "paired_cluster_delta",
    "parity_rules",
    "seed_for",
    "to_markdown",
    "write_report",
]
