"""Lead-time specialist entry points for the shared runner."""

from collections.abc import Mapping
from pathlib import Path
from typing import ClassVar

from amber.core.agent.pipeline import PipelineSpec
from amber.core.contract import SpecialistId, StrictModel
from amber.core.contract.tasks.lead_time import CheckQuoteTask
from amber.core.specialist import BaseSpecialist, RunContext, ToolEntry, register_specialist
from amber.specialists.lead_time.config import load_config
from amber.specialists.lead_time.pipeline import CHECK_QUOTE_PIPELINE, QuoteCheckState


@register_specialist
class LeadTimeSpecialist(BaseSpecialist):
    id: ClassVar[SpecialistId] = "lead_time_prediction"
    version: ClassVar[str] = "0.1.0"
    tools: ClassVar[Mapping[str, ToolEntry]] = {
        "lead_time.check_quote": ToolEntry(
            CheckQuoteTask, ("lead_time.quote_check",), "small", "Check a delivery quote."
        ),
    }

    def pipeline(self, tool: str) -> PipelineSpec:
        return CHECK_QUOTE_PIPELINE

    async def pre_core(self, tool: str, task: StrictModel, ctx: RunContext) -> QuoteCheckState:
        if not isinstance(task, CheckQuoteTask):
            raise TypeError("Lead-time quote check requires CheckQuoteTask")
        config = load_config(Path(__file__).resolve().parents[4] / "config")
        return QuoteCheckState(task, config.clock_phrases)
