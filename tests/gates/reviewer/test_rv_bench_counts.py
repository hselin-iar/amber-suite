"""Gate: reviewer bench counts match DOC3-reviewer_challenger §P.10 "Splits": the dev split's
planted counts per issue, the families' sealed counts (sum 50) and the bench sizes."""

from __future__ import annotations

from collections import Counter

from amber.eval import splits
from amber.generator.families.reviewer import (
    abstention,
    adversarial,
    assumption_scope,
    consistency,
    equivalence,
    memo,
    pairwise,
    source_support,
)

DOC3_DEV_PLANTED = {
    "RV-PI-SS-01": 4,
    "RV-PI-SS-02": 2,
    "RV-PI-SS-03": 4,
    "RV-PI-SS-04": 2,
    "RV-PI-SS-05": 2,
    "RV-PI-SS-06": 2,
    "RV-PI-SS-07": 2,
    "RV-PI-EQ-01": 2,
    "RV-PI-EQ-02": 2,
    "RV-PI-EQ-03": 1,
    "RV-PI-EQ-04": 2,
    "RV-PI-EQ-05": 1,
    "RV-PI-CC-01": 1,
    "RV-PI-AS-01": 1,
    "RV-PI-SC-01": 1,
    "RV-PI-EV-01": 1,
}
DOC3_SEALED_PLANTED = {
    "RV-PI-SS-01": 6,
    "RV-PI-SS-02": 4,
    "RV-PI-SS-03": 6,
    "RV-PI-SS-04": 3,
    "RV-PI-SS-05": 4,
    "RV-PI-SS-06": 4,
    "RV-PI-SS-07": 3,
    "RV-PI-EQ-01": 3,
    "RV-PI-EQ-02": 3,
    "RV-PI-EQ-03": 2,
    "RV-PI-EQ-04": 3,
    "RV-PI-EQ-05": 2,
    "RV-PI-CC-01": 2,
    "RV-PI-AS-01": 2,
    "RV-PI-SC-01": 2,
    "RV-PI-EV-01": 1,
}


def test_dev_split_planted_counts_match_doc3() -> None:
    cases, _ = splits.materialise("dev", specialist="reviewer_challenger")
    rows = [r for c in cases for r in c.key.rows]
    planted = Counter(r.planted_issue_id for r in rows if r.planted_issue_id is not None)
    assert dict(planted) == DOC3_DEV_PLANTED
    assert sum(planted.values()) == 30
    assert len(rows) == 60


def test_sealed_counts_match_doc3_and_sum_to_50() -> None:
    families = {
        **source_support.SEALED_COUNTS,
        **equivalence.SEALED_COUNTS,
        **consistency.SEALED_COUNTS,
        **assumption_scope.SEALED_COUNTS,
        **abstention.SEALED_COUNTS,
    }
    assert families == DOC3_SEALED_PLANTED
    assert sum(families.values()) == 50


def test_bench_sizes_match_doc3() -> None:
    assert sum(pairwise.BENCH_COUNTS.values()) == 20
    assert sum(consistency.BENCH_COUNTS.values()) == 20
    assert sum(memo.BENCH_COUNTS.values()) == 10
    assert sum(adversarial.SPLIT_COUNTS.values()) == 11


def test_adversarial_split_planted_counts_match_family_table() -> None:
    cases, _ = splits.materialise("adversarial", specialist="reviewer_challenger")
    planted = Counter(r.planted_issue_id for c in cases for r in c.key.rows if r.planted_issue_id)
    assert dict(planted) == adversarial.SPLIT_COUNTS
