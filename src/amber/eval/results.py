"""The harness's file seam to `deployment.compare_runs` (DOC3-private_deployment §P.2.7, DP-S-3).

`eval/harness.py` writes `reports/eval/<eval_run_id>/manifest.json` (one `EvalRunManifest`) and
`cases.jsonl` (one `EvalCaseResult` per case x specialist x repeat). The receiver owns these
models in `core/contract/tasks/deployment.py`; this module re-exports them under the names the
harness, scorers and scorecard import. `ModelEntryView` / `HardwareProfile` here are the eval
manifest shapes (`EvalModelEntryView` / `EvalHardwareProfile`), not the finding-payload types of
the same name in `tasks/deployment.py`.
"""

from __future__ import annotations

from amber.core.contract.tasks.deployment import (
    EvalCaseResult,
    EvalFieldScore,
    EvalItemResult,
    EvalRunManifest,
    FieldScore,
    LatencySample,
    Sha256,
)
from amber.core.contract.tasks.deployment import EvalHardwareProfile as HardwareProfile
from amber.core.contract.tasks.deployment import EvalMode as Mode
from amber.core.contract.tasks.deployment import EvalModelEntryView as ModelEntryView

__all__ = [
    "EvalCaseResult",
    "EvalFieldScore",
    "EvalItemResult",
    "EvalRunManifest",
    "FieldScore",
    "HardwareProfile",
    "LatencySample",
    "Mode",
    "ModelEntryView",
    "Sha256",
]
