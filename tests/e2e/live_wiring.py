"""Live wiring for the hero demo: the same real coordinator, specialists and store as the keyless
hero server, but agentic mode on the real `LLMGateway` (Gemini API free tier, `cloud` entries of
`config/models.yaml`). Needs AMBER_PRIMARY_API_KEY and AMBER_REVIEWER_API_KEY in the environment.

This is the production composition without a deployment runtime: the `cloud` profile is not a
guarded one, so the gateway keeps the A5 allow-all egress stub. Budgets are set here, for the live
run only: the `cloud` profile file keeps its fail-closed placeholders (1 token, 1 ms).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar, Literal

from amber.core.contract.tasks.deployment import BudgetCaps, ProfileView
from amber.core.specialist import RunContext
from tests.e2e.hero_wiring import HeroWiring

LIVE_LABEL = "Synthetic documents. Live Gemini models (free tier). Not production."
LLM_RETRIES = 4
"""Same-alias retries of a 5xx/connection/429 per model call (the gateway's `retries`)."""

LIVE_CAPS = {
    "small": BudgetCaps(tools=500, tokens=5_000_000, wall_ms=2_700_000),
    "medium": BudgetCaps(tools=2_000, tokens=20_000_000, wall_ms=2_700_000),
    "large": BudgetCaps(tools=10_000, tokens=100_000_000, wall_ms=3_600_000),
}
"""The live demo's own choice (the profile values are unsigned `no_public_default`). Small is
DOC2-overall S.3. Medium is above its 30: one quote levelled live raised 11 to 12 review targets,
and the reviewer's fixed steps take 4 to 5 tool calls each."""


class LiveWiring(HeroWiring):
    """Agentic mode, the real gateway from `ProductionRunWiring`, real per-size budgets."""

    label: ClassVar[str] = LIVE_LABEL
    with_reviewer: ClassVar[bool] = True

    def __init__(self, **kwargs: Any) -> None:
        if "snapshots_dir" not in kwargs and "data_dir" in kwargs:
            kwargs["snapshots_dir"] = Path(kwargs["data_dir"]).parent / "snapshots"
        # Real dates: whether an uploaded quote has expired depends on today.
        kwargs.pop("clock", None)
        super().__init__(llm_retries=LLM_RETRIES, **kwargs)

    def profile(self, profile_id: str) -> ProfileView:
        _ = profile_id
        base = super().profile(profile_id)
        # `read_documents`: compliance and bid leveling read every equipment class with the model,
        # one question a step. In the open tool loop a live model spent the whole budget on
        # dictionary look-ups, and the fixed code steps read headings as bid items.
        return base.model_copy(update={"max_budgets": LIVE_CAPS, "flags": {"read_documents": True}})

    def context(self, **kwargs: Any) -> RunContext:
        return super(HeroWiring, self).context(**kwargs)

    def mode(self, specialist_id: str, profile: ProfileView) -> Literal["agentic", "pipeline"]:
        """The reviewer runs its fixed steps with one model question per finding: in the open
        loop a live model used all 8 tool calls of an item without ever submitting a verdict."""
        if specialist_id == "reviewer_challenger":
            return "pipeline"
        return super().mode(specialist_id, profile)
