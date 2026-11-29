from decimal import Decimal

from amber.core.contract.tasks.compliance import Condition
from amber.core.contract.tasks.compliance import StrictModel


class DbLevel(StrictModel):
    value: Decimal
    weighting: str | None
    distance_m: Decimal | None
    measurement: str | None
    octave_band_hz: Decimal | None


def parse(text_value: Decimal, unit: str, cond: Condition) -> DbLevel:
    normalized_unit = unit.strip().casefold()
    if normalized_unit not in ("db", "dba"):
        raise ValueError(f"not a decibel unit: {unit!r}")
    expected_weighting = "A" if normalized_unit == "dba" else "none"
    if cond.weighting is not None and cond.weighting != expected_weighting:
        raise ValueError("decibel unit and condition weighting disagree")
    return DbLevel(
        value=text_value,
        weighting=cond.weighting or expected_weighting,
        distance_m=cond.distance_m,
        measurement=cond.measurement,
        octave_band_hz=cond.octave_band_hz,
    )


def comparable(req: DbLevel, off: DbLevel) -> tuple[bool, str]:
    fields = ("weighting", "distance_m", "measurement", "octave_band_hz")
    mismatches = [field for field in fields if getattr(req, field) != getattr(off, field)]
    if mismatches:
        return False, "condition mismatch: " + ", ".join(mismatches)
    return True, "decibel conditions match"
