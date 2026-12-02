"""Lead-time specialist entry points for the shared runner."""

from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from amber.core.agent.pipeline import PipelineSpec
from amber.core.contract import SpecialistId, StrictModel
from amber.core.contract.tasks.lead_time import CheckQuoteTask, EstimateLeadTimeTask
from amber.core.specialist import BaseSpecialist, RunContext, ToolEntry, register_specialist
from amber.specialists.lead_time.config import load_config
from amber.specialists.lead_time.pipeline import (
    CHECK_QUOTE_PIPELINE,
    ESTIMATE_PIPELINE,
    EstimateState,
    QuoteCheckState,
)

_PIPELINES = {
    "lead_time.check_quote": CHECK_QUOTE_PIPELINE,
    "lead_time.estimate_lead_time": ESTIMATE_PIPELINE,
}


@register_specialist
class LeadTimeSpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = "lead_time_prediction"
    version: ClassVar[str] = "0.1.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "lead_time.check_quote": ToolEntry(
            CheckQuoteTask, ("lead_time.quote_check",), "small", "Check a delivery quote."
        ),
        "lead_time.estimate_lead_time": ToolEntry(
            EstimateLeadTimeTask,
            ("lead_time.lead_time_estimate",),
            "medium",
            "Estimate delivery lead time from verified evidence.",
        ),
    }

    def pipeline(self, tool: str) -> PipelineSpec:
        return _PIPELINES[tool]

    async def pre_core(
        self, tool: str, task: StrictModel, ctx: RunContext
    ) -> QuoteCheckState | EstimateState:
        config = load_config(Path(__file__).resolve().parents[4] / "config")
        if isinstance(task, CheckQuoteTask):
            return QuoteCheckState(task, config.clock_phrases)
        if isinstance(task, EstimateLeadTimeTask):
            return EstimateState(task, config)
        raise TypeError(f"Unsupported lead-time task for {tool}")
