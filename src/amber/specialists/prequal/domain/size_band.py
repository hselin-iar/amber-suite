"""Group package values using the configured pre-qualification size bands."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

type SizeBand = Literal["UNSPECIFIED", "USD_0_1M", "USD_1M_5M", "USD_5M_25M", "USD_25M_PLUS"]


@dataclass(frozen=True)
class SizeBandCfg:
    first: Decimal
    second: Decimal
    third: Decimal

    def __post_init__(self) -> None:
        if not 0 < self.first < self.second < self.third:
            raise ValueError("Size-band bounds must be strictly increasing and positive")


def size_band_for(value: Decimal | None, cfg: SizeBandCfg) -> SizeBand:
    if value is None:
        return "UNSPECIFIED"
    if value < 0:
        raise ValueError("Package value cannot be negative")
    if value < cfg.first:
        return "USD_0_1M"
    if value < cfg.second:
        return "USD_1M_5M"
    if value < cfg.third:
        return "USD_5M_25M"
    return "USD_25M_PLUS"
