"""Schedule reader registry and format sniffer (DOC3 §P.12, §P.13 row 5)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from amber.core.contract.tasks.schedule_risk import ScheduleFormat
from amber.specialists.schedule_risk.adapters.csv_bundle import read_csv_bundle
from amber.specialists.schedule_risk.adapters.jvm import jvm_available
from amber.specialists.schedule_risk.adapters.mpxj_reader import read_schedule_mpxj
from amber.specialists.schedule_risk.adapters.raw_tables import (
    parse_mspdi_to_model,
    parse_xer_to_model,
)
from amber.specialists.schedule_risk.models import ScheduleModel

__all__ = ["ScheduleReaderRegistry", "sniff_schedule_format"]


def sniff_schedule_format(path: str | Path) -> ScheduleFormat:
    """Detect XER, MSPDI, PMXML, CSV, or MPP from path or header bytes."""
    p = Path(path)
    if p.is_dir():
        return "CSV"
    suffix = p.suffix.lower()
    if suffix == ".xer":
        return "XER"
    if suffix == ".mpp":
        return "MPP"
    if suffix == ".csv":
        return "CSV"
    head = p.read_bytes()[:512].lstrip()
    if head.startswith(b"ERMHDR"):
        return "XER"
    if b"schemas.microsoft.com/project" in head:
        return "MSPDI"
    if b"xmlns" in head and b"primavera" in head.lower():
        return "PMXML"
    if suffix == ".xml":
        return "MSPDI"
    raise ValueError(f"Unsupported or unrecognized schedule file format: {p}")


class ScheduleReaderRegistry:
    """Dispatches schedule parsing by format with raw-table fallback for XER/MSPDI."""

    def read(
        self,
        path: str | Path,
        *,
        document_id: str,
        document_version_hash: str,
        schedule_version_id: str | None = None,
        prefer_mpxj: bool = True,
    ) -> ScheduleModel:
        p = Path(path)
        fmt = sniff_schedule_format(p)
        if fmt == "CSV":
            return read_csv_bundle(
                p,
                document_id=document_id,
                document_version_hash=document_version_hash,
                schedule_version_id=schedule_version_id,
            )
        if prefer_mpxj and jvm_available():
            return read_schedule_mpxj(
                p,
                document_id=document_id,
                document_version_hash=document_version_hash,
                fmt=fmt,
                schedule_version_id=schedule_version_id,
            )
        if fmt == "XER":
            return parse_xer_to_model(
                p.read_text(encoding="utf-8", errors="replace"),
                document_id=document_id,
                document_version_hash=document_version_hash,
                schedule_version_id=schedule_version_id,
            )
        if fmt == "MSPDI":
            return parse_mspdi_to_model(
                p.read_text(encoding="utf-8", errors="replace"),
                document_id=document_id,
                document_version_hash=document_version_hash,
                schedule_version_id=schedule_version_id,
            )
        raise RuntimeError(f"Format {fmt} requires JVM + MPXJ to parse")

    def read_via_opener(
        self,
        document_id: str,
        *,
        open_original: Callable[[str], tuple[Path, str]],
        prefer_mpxj: bool = True,
    ) -> ScheduleModel:
        """Open original file path via `ctx.docs.open_original` port/fake and parse."""
        path, version_hash = open_original(document_id)
        return self.read(
            path,
            document_id=document_id,
            document_version_hash=version_hash,
            prefer_mpxj=prefer_mpxj,
        )
