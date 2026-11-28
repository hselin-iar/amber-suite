"""Determine whether an interval has enough measured calibration evidence."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CalibrationCfg:
    min_comparable: int | None
    target_coverage: float
    tolerance: float


@dataclass(frozen=True)
class CoverageCheck:
    p80_coverage: float
    time_ordered: bool


def interval_calibration(
    n_comparable: int,
    coverage: CoverageCheck | None,
    drift: bool,
    cfg: CalibrationCfg,
) -> tuple[bool, str]:
    if cfg.min_comparable is None:
        return False, "Minimum comparable-order count is unset (A2-C2)"
    if n_comparable < cfg.min_comparable:
        return (
            False,
            f"{n_comparable} comparable resolved orders; minimum {cfg.min_comparable} (A2-C2)",
        )
    if drift:
        return False, "Recent coverage is below target (A2-C4)"
    if coverage is None or not coverage.time_ordered:
        return False, "No time-ordered holdout coverage"
    lower = cfg.target_coverage - cfg.tolerance
    upper = cfg.target_coverage + cfg.tolerance
    if not lower <= coverage.p80_coverage <= upper:
        return False, "Holdout coverage is outside the target tolerance"
    return True, "Time-ordered holdout coverage is within tolerance"
