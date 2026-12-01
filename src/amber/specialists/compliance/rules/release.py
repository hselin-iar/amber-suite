from decimal import Decimal

from amber.core.contract.tasks.compliance import Verdict
from amber.specialists.compliance.models import CheckRun, RuleEffect
from amber.specialists.compliance.rules.ids import SC_7
from amber.specialists.compliance.rules.verdict import is_downgrade


def apply_sc7(
    verdicts: dict[str, Verdict],
    requirement_evidence: dict[str, list[str]],
    claim_evidence: dict[str, list[str]],
    verified_evidence_ids: set[str],
) -> RuleEffect:
    overrides: dict[str, Verdict] = {}
    failures: list[str] = []
    for pair, verdict in verdicts.items():
        required_ids = requirement_evidence.get(pair, [])
        claim_ids = claim_evidence.get(pair, [])
        if not required_ids or not all(item in verified_evidence_ids for item in required_ids):
            candidate: Verdict = "missing_evidence"
        elif verdict != "missing_evidence" and (
            not claim_ids or not all(item in verified_evidence_ids for item in claim_ids)
        ):
            candidate = "cannot_assess"
        else:
            continue
        if verdict in ("cannot_assess", "missing_evidence"):
            continue
        if not is_downgrade(verdict, candidate):
            raise ValueError(f"SC-7 would raise verdict for {pair!r}")
        overrides[pair] = candidate
        failures.append(pair)
    return RuleEffect(
        rule_id=SC_7,
        verdict_overrides=overrides,
        checks=[
            CheckRun(
                check_id=SC_7,
                result="fail" if failures else "pass",
                location=",".join(failures) if failures else None,
                message="Verified requirement and claim evidence required.",
            )
        ],
    )


def apply_sc14(
    *,
    verified_all: bool,
    agreement: Decimal,
    tier: str,
    qualifier: str,
    judgment: bool,
    capability_downgrade: bool,
    calibration: dict[str, Decimal] | None,
    verdict_class: str,
    compliant_lb: Decimal,
    adverse_lb: Decimal,
    agreement_min: Decimal,
) -> tuple[str, str]:
    if not 0 <= agreement_min <= 1 or not 0 <= compliant_lb <= 1 or not 0 <= adverse_lb <= 1:
        raise ValueError("calibration and agreement thresholds must be between zero and one")
    if not verified_all:
        band = "low"
    else:
        band = "high" if agreement >= 1 else "medium" if agreement >= agreement_min else "low"
    if tier in ("document_ocr", "document_vlm") or qualifier in ("typical", "approx"):
        band = _min_band(band, "medium")
    if judgment and capability_downgrade:
        band = _min_band(band, "medium")
    if calibration is None or band not in calibration:
        return "low", "uncalibrated"
    lower_bound = calibration[band]
    required = compliant_lb if verdict_class == "compliant" else adverse_lb
    if lower_bound < required:
        return "low", "calibration threshold not met"
    return band, "measured"


def _min_band(current: str, cap: str) -> str:
    rank = {"low": 0, "medium": 1, "high": 2}
    if current not in rank or cap not in rank:
        raise ValueError("invalid confidence band")
    return current if rank[current] <= rank[cap] else cap
