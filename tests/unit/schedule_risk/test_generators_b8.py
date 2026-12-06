"""B8 unit tests for schedule_risk synthetic generators & reference_cpm agreement (DOC4 B8)."""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime
from pathlib import Path

from amber.generator.case import write_case
from amber.generator.families import get_family, load_families
from amber.generator.families.schedule_risk.mutators import build_dc_schedule, serialize_schedule
from amber.generator.families.schedule_risk.reference import (
    AgreementCheck,
    verify_schedule_agreement,
)

SR_FAMILIES = (
    "schedule_risk.dc_health",
    "schedule_risk.procurement_assess",
    "schedule_risk.scenarios",
    "schedule_risk.adversarial",
)


def _hashes(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def test_schedule_risk_families_registered_and_deterministic(tmp_path: Path) -> None:
    load_families()
    for fname in SR_FAMILIES:
        fam = get_family(fname)
        c1 = fam.generate(1, fam.params_model())
        c2 = fam.generate(1, fam.params_model())
        slug = fname.split(".")[-1]
        assert _hashes(write_case(c1, tmp_path / f"{slug}_a")) == _hashes(
            write_case(c2, tmp_path / f"{slug}_b")
        )


def test_reference_cpm_agrees_on_generated_xer_and_mspdi(tmp_path: Path) -> None:
    sched = build_dc_schedule(
        project_id=77,
        project_code="REF-77",
        project_name="Reference Agreement Check",
        data_date=datetime(2026, 11, 18, 8, 0),
    )
    for fmt in ("XER", "MSPDI"):
        fname, _, content = serialize_schedule(sched, fmt)
        fpath = tmp_path / fname
        fpath.write_bytes(content)
        res = verify_schedule_agreement(
            fpath,
            document_id=f"DOC-{fmt}",
            document_version_hash=hashlib.sha256(content).hexdigest(),
        )
        assert res == AgreementCheck(agreed=True, finish_delta_days=0)


def test_reference_cpm_mismatch_logs_warning_and_excludes(
    tmp_path: Path, monkeypatch: object, caplog: object
) -> None:
    from dataclasses import replace
    from datetime import timedelta

    from amber.eval import reference_cpm
    from amber.generator.families.schedule_risk import reference as ref_mod

    sched = build_dc_schedule(
        project_id=78,
        project_code="REF-78",
        project_name="Divergence Guard",
        data_date=datetime(2026, 11, 18, 8, 0),
    )
    fname, _, content = serialize_schedule(sched, "XER")
    fpath = tmp_path / fname
    fpath.write_bytes(content)

    orig_solve = reference_cpm.solve_reference_cpm

    def _shifted(model: object) -> object:
        out = orig_solve(model)  # type: ignore[arg-type]
        return replace(out, finish_date=out.finish_date + timedelta(days=2))

    monkeypatch.setattr(ref_mod, "solve_reference_cpm", _shifted)  # type: ignore[attr-defined]
    caplog.set_level(logging.WARNING)  # type: ignore[attr-defined]
    res = verify_schedule_agreement(
        fpath,
        document_id="DOC-SHIFT",
        document_version_hash=hashlib.sha256(content).hexdigest(),
    )
    assert res.agreed is False
    assert res.finish_delta_days == 2
    assert "excluding" in caplog.text  # type: ignore[attr-defined]
