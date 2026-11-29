"""Allocate normalized lead-time days to documented stages."""

from collections.abc import Sequence

from amber.core.contract.tasks.lead_time import (
    ConversionLine,
    DriverLine,
    Stage,
    StageCode,
    Testing,
)
from amber.specialists.lead_time.models import ClockContext


class StageSumError(ValueError):
    """Known stages exceed the duration available for fabrication."""


def build_stages(
    p50_days: int,
    p80_days: int,
    conversions: Sequence[ConversionLine],
    ctx: ClockContext,
    testing: Testing,
    residual_source: str,
) -> tuple[list[Stage], list[DriverLine]]:
    codes = {code for line in conversions for code in line.stage_codes}
    durations: dict[StageCode, tuple[int, int, str]] = {
        "APPROVAL": (ctx.approval_p50, ctx.approval_p80, ctx.approval_source),
        "SHIPPING": (ctx.shipping_p50, ctx.shipping_p80, ctx.shipping_source),
    }
    if ctx.release_days is not None:
        durations["RELEASE"] = (ctx.release_days, ctx.release_days, "config:release_stage_days")
    if ctx.acceptance_days is not None:
        durations["ACCEPTANCE"] = (
            ctx.acceptance_days,
            ctx.acceptance_days,
            "config:acceptance_days",
        )
    if testing == "witness_fat" and ctx.witness_fat_days is not None:
        codes.add("WITNESS_FAT")
        durations["WITNESS_FAT"] = (
            ctx.witness_fat_days,
            ctx.witness_fat_days,
            "config:witness_fat_stage_days",
        )

    stages = [
        Stage(stage=code, p50_days=low, p80_days=high, source=source)
        for code, (low, high, source) in durations.items()
        if code in codes
    ]
    fabrication = p50_days - sum(stage.p50_days for stage in stages)
    fabrication_upper = p80_days - sum(stage.p80_days or 0 for stage in stages)
    if fabrication < 0:
        raise StageSumError("Stage totals exceed the P50 duration")
    stages.append(
        Stage(
            stage="FABRICATION",
            p50_days=fabrication,
            p80_days=fabrication_upper if fabrication_upper >= fabrication else None,
            source=residual_source,
        )
    )
    order: tuple[StageCode, ...] = (
        "APPROVAL",
        "RELEASE",
        "FABRICATION",
        "FACTORY_TEST",
        "WITNESS_FAT",
        "SHIPPING",
        "CUSTOMS",
        "DELIVERY",
        "ACCEPTANCE",
    )
    stages.sort(key=lambda stage: order.index(stage.stage))
    drivers: list[DriverLine] = []
    if "RELEASE" in codes and ctx.release_days is None:
        drivers.append(
            DriverLine(
                driver_id="DRV-CLOCK_ASSUMED-1",
                kind="clock_assumed",
                effect="unquantified",
                reason="No sourced release duration is configured.",
                config_key="release_stage_days",
            )
        )
    return stages, drivers


def stage_sum_ok(stages: Sequence[Stage], p50_days: int) -> bool:
    return abs(sum(stage.p50_days for stage in stages) - p50_days) <= 1
