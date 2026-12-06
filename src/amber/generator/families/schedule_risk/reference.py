"""Reference-CPM vs reader agreement guard for generated schedules (DOC3-schedule_risk §P.10)."""

from __future__ import annotations

import hashlib
import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from amber.eval.reference_cpm import solve_reference_cpm
from amber.specialists.schedule_risk.adapters.registry import ScheduleReaderRegistry
from amber.specialists.schedule_risk.domain.cpm import run_cpm
from amber.specialists.schedule_risk.domain.graph import find_cycles

__all__ = ["AgreementCheck", "verify_schedule_agreement", "verify_schedule_bytes"]

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class AgreementCheck:
    """Result of comparing `solve_reference_cpm` against `ScheduleReaderRegistry` + `solve_cpm`."""

    agreed: bool
    finish_delta_days: int
    reason: str | None = None


def verify_schedule_agreement(
    schedule_path: Path,
    *,
    document_id: str,
    document_version_hash: str,
) -> AgreementCheck:
    """Verify MPXJ/raw-table reader and our CPM solver match `solve_reference_cpm` within 0 wd."""
    readers = ScheduleReaderRegistry()
    model = readers.read(
        schedule_path,
        document_id=document_id,
        document_version_hash=document_version_hash,
        prefer_mpxj=True,
    )
    if not model.reader_agreement:
        _LOG.warning(
            "Schedule %s reader disagreed with raw table cross-check; excluding.",
            document_id,
        )
        return AgreementCheck(agreed=False, finish_delta_days=999, reason="reader_disagreement")
    if find_cycles(model.relationships):
        return AgreementCheck(agreed=True, finish_delta_days=0, reason="cyclic_schedule")
    cpm_ours = run_cpm(model)
    cpm_ref = solve_reference_cpm(model)
    delta = abs((cpm_ours.finish_date - cpm_ref.finish_date).days)
    if delta > 0:
        _LOG.warning(
            "Schedule %s finish delta %d days between domain CPM and reference_cpm; excluding.",
            document_id,
            delta,
        )
        return AgreementCheck(agreed=False, finish_delta_days=delta, reason="cpm_finish_mismatch")
    return AgreementCheck(agreed=True, finish_delta_days=0)


def verify_schedule_bytes(
    content: bytes,
    *,
    file_name: str,
    document_id: str,
    document_version_hash: str | None = None,
) -> AgreementCheck:
    """Materialize `content` into a temp file and run `verify_schedule_agreement`."""
    vhash = document_version_hash or ("sha256:" + hashlib.sha256(content).hexdigest())
    with tempfile.TemporaryDirectory(prefix="sr_ref_") as tmp:
        path = Path(tmp) / file_name
        path.write_bytes(content)
        return verify_schedule_agreement(
            path,
            document_id=document_id,
            document_version_hash=vhash,
        )
