"""`deployment.compare_runs` through the specialist shell (DOC3-private_deployment §P.3.8, §P.3.9,
§P.11 `test_parity_end_to_end`): recorded synthetic eval runs from the `parity` family, zero model
calls, every parity finding cites verified SYS- evidence, PD-20 blocks with its open item, and a
refused pair reports no measured gap."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from amber.deployment import artefacts
from amber.deployment.compare import lint_disclosure
from amber.deployment.steps.compare_runs import bind_eval_root
from amber.generator.families.deployment.parity import FAMILY, ParityParams
from tests.integration.deployment.test_check_profile import (
    _run,  # pyright: ignore[reportPrivateUsage]
    api_facts,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)

TOOL = "deployment.compare_runs"
pytestmark = pytest.mark.asyncio


@pytest.fixture
def eval_root(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "reports" / "eval"
    bind_eval_root(root)
    yield root
    bind_eval_root(None)


def _write(root: Path, scenario: str) -> dict[str, object]:
    case = FAMILY.generate(5, ParityParams(scenario=scenario, n_cases=6))  # type: ignore[arg-type]
    for doc in case.documents:
        run_id, name = doc.file_name.split(".", 1)
        (root / run_id).mkdir(parents=True, exist_ok=True)
        (root / run_id / name).write_bytes(doc.content)
    return dict(case.request["task"])


async def test_parity_end_to_end_pd20_blocks(tmp_path: Path, eval_root: Path) -> None:
    run = await _run(tmp_path, tool=TOOL, task=_write(eval_root, "PAR-04"))
    env = run.envelope
    assert run.llm.calls == []
    assert env.errors == []
    assert env.status == "blocked"
    assert "PD-20 fired for spec_submittal_compliance" in env.summary
    assert not any(c.check_id == "VERIFIER" for c in env.checks_run)
    gaps = [f for f in env.findings if f.type == "parity_gap"]
    assert [(g.severity, g.payload["gap_kind"]) for g in gaps] == [
        ("blocking", "dangerous_error_excess")
    ]
    assert [o.reason_code for o in env.open_items] == ["POLICY_DECISION_NEEDED"]
    assert env.open_items[0].finding_ids == [gaps[0].finding_id]
    assert env.review.status == "REQUIRED"
    assert {d.ref_id for d in env.depends_on} >= {
        f"eval:{env.findings[0].payload['baseline_eval_run_id']}",
        f"eval:{env.findings[0].payload['candidate_eval_run_id']}",
    }
    assert all(f.confidence.method == "paired_case_bootstrap" for f in env.findings)
    assert lint_disclosure(env.summary) == []
    assert artefacts.bound_run() is None


async def test_parity_identical_runs_complete(tmp_path: Path, eval_root: Path) -> None:
    run = await _run(tmp_path, tool=TOOL, task=_write(eval_root, "PAR-01"))
    env = run.envelope
    assert env.status == "complete"
    assert env.open_items == []
    assert {f.type for f in env.findings} == {"parity_metric"}


@pytest.mark.parametrize(
    ("scenario", "field"),
    [("PAR-08", "/task/case_set_hash"), ("PAR-10", "/task/candidate_eval_run_id")],
)
async def test_refused_pair_reports_no_gap(
    tmp_path: Path, eval_root: Path, scenario: str, field: str
) -> None:
    run = await _run(tmp_path, tool=TOOL, task=_write(eval_root, scenario))
    env = run.envelope
    assert env.status == "blocked"
    assert [(e.code, e.field) for e in env.errors] == [("SCHEMA_INVALID", field)]
    assert env.findings == []


async def test_unbound_eval_root_is_blocked(tmp_path: Path) -> None:
    bind_eval_root(None)
    task = {
        "baseline_eval_run_id": "EVAL-A",
        "candidate_eval_run_id": "EVAL-B",
        "case_set_hash": "sha256:" + "a" * 64,
    }
    run = await _run(tmp_path, tool=TOOL, task=task)
    assert run.envelope.status == "blocked"
    assert [e.code for e in run.envelope.errors] == ["POLICY_BLOCKED"]
