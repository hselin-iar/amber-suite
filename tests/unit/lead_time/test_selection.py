import pytest
import scoringrules  # pyright: ignore[reportMissingTypeStubs]

from amber.specialists.lead_time.domain.calibration import (
    CalibrationCfg,
    CoverageCheck,
    interval_calibration,
)
from amber.specialists.lead_time.domain.selection import (
    DevCaseResult,
    Forecast,
    SelectionCfg,
    interval_score,
    pinball,
    select_pool_method,
)


def test_interval_calibration_requires_history_and_holdout() -> None:
    cfg = CalibrationCfg(min_comparable=30, target_coverage=0.8, tolerance=0.10)
    coverage = CoverageCheck(p80_coverage=0.8, time_ordered=True)
    assert interval_calibration(0, coverage, False, cfg)[0] is False
    assert interval_calibration(30, None, False, cfg)[0] is False
    assert interval_calibration(30, coverage, True, cfg)[0] is False
    assert interval_calibration(30, coverage, False, cfg)[0] is True
    assert interval_calibration(30, coverage, False, CalibrationCfg(None, 0.8, 0.1))[0] is False


def test_interval_score_and_pinball() -> None:
    assert interval_score(20, 40, 30) == 20
    assert interval_score(20, 40, 42) == 40
    assert pinball(40, 50, 0.8) == pytest.approx(8)
    assert pinball(50, 40, 0.8) == pytest.approx(2)
    with pytest.raises(ValueError, match="ordered"):
        interval_score(40, 20, 30)


def test_select_pool_method_needs_improvement_and_reliable_coverage() -> None:
    cfg = SelectionCfg(0.2, 0.70, 0.02, 15, 100, 0.95)
    lp = Forecast(10, 30, 45)
    qa = Forecast(20, 32, 40)
    cases = [DevCaseResult(str(i), "electrical", 30, True, lp, qa) for i in range(16)]
    assert select_pool_method(cases, cfg, seed=3).default == "quantile_average"
    assert select_pool_method(cases, cfg, seed=3).method_by_family == {}
    worse = [
        DevCaseResult(str(i), "electrical", 30, True, lp, Forecast(20, 29, 40)) for i in range(16)
    ]
    assert select_pool_method(worse, cfg, seed=3).default == "linear_pool"
    mechanical = [DevCaseResult(f"m{i}", "mechanical", 30, True, lp, lp) for i in range(16)]
    assert select_pool_method(cases + mechanical, cfg, seed=3).method_by_family == {
        "electrical": "quantile_average",
        "mechanical": "linear_pool",
    }


@pytest.mark.parametrize("observed", [18.0, 30.0, 42.0])
def test_interval_score_vs_scoringrules(observed: float) -> None:
    assert scoringrules.interval_score(observed, 20, 40, 0.2) == pytest.approx(
        interval_score(20, 40, observed)
    )
    assert scoringrules.quantile_score(observed, 40, 0.8) == pytest.approx(
        pinball(40, observed, 0.8)
    )
