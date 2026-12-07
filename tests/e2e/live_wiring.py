"""Live wiring for the hero demo: the same real coordinator, specialists and store as the keyless
hero server, but agentic mode on the real `LLMGateway` (Gemini API free tier, `cloud` entries of
`config/models.yaml`). Needs AMBER_PRIMARY_API_KEY and AMBER_REVIEWER_API_KEY in the environment.

This is the production composition without a deployment runtime: the `cloud` profile is not a
guarded one, so the gateway keeps the A5 allow-all egress stub. Budgets are set here, for the live
run only: the `cloud` profile file keeps its fail-closed placeholders (1 token, 1 ms).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from amber.core.contract.tasks.deployment import BudgetCaps, ProfileView
from amber.core.specialist import RunContext
from tests.e2e.hero_wiring import HeroWiring

LIVE_LABEL = "Synthetic documents. Live Gemini models (free tier). Not production."
LLM_RETRIES = 4
"""Same-alias retries of a 5xx/connection/429 per model call (the gateway's `retries`)."""

LIVE_CAPS = {
    "small": BudgetCaps(tools=10, tokens=200_000, wall_ms=900_000),
    "medium": BudgetCaps(tools=30, tokens=400_000, wall_ms=900_000),
    "large": BudgetCaps(tools=80, tokens=800_000, wall_ms=900_000),
}
"""Tools: DOC2-overall S.3 (small 10, medium 30, large 80). Tokens and wall_ms are the live demo's
own choice (the profile values are unsigned `no_public_default`); the clock is a fixed fake one,
so `wall_ms` never fires and a run is bounded by tools and tokens."""


class LiveWiring(HeroWiring):
    """Agentic mode, the real gateway from `ProductionRunWiring`, real per-size budgets."""

    label: ClassVar[str] = LIVE_LABEL
    with_reviewer: ClassVar[bool] = True

    def __init__(self, **kwargs: Any) -> None:
        if "snapshots_dir" not in kwargs and "data_dir" in kwargs:
            kwargs["snapshots_dir"] = Path(kwargs["data_dir"]).parent / "snapshots"
        super().__init__(llm_retries=LLM_RETRIES, **kwargs)

    def profile(self, profile_id: str) -> ProfileView:
        _ = profile_id
        base = super().profile(profile_id)
        return base.model_copy(update={"max_budgets": LIVE_CAPS, "flags": {}})

    def context(self, **kwargs: Any) -> RunContext:
        return super(HeroWiring, self).context(**kwargs)
