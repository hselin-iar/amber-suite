"""Ablations A0-A9 (DOC2 §2.9; Must: A0, A1, A2, A9; Should: A3-A8).

An ablation is a change to the run configuration, never to the scorer. The harness applies it to
a `RunConfig` and hands the result to the specialist's runner, which reads `mode`, `profile` and
`flags`. Flags the runner does not support make that runner refuse the ablation
(`AblationUnsupported`), so an unsupported ablation is reported as not run, never as "no effect".
Specialist ablations (`A-LT1` ...) are rule-pack overlays registered by their track.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Literal

from amber.eval.results import Mode

__all__ = [
    "ABLATIONS",
    "Ablation",
    "AblationUnsupported",
    "RunConfig",
    "get_ablation",
    "register_ablation",
]


class AblationUnsupported(RuntimeError):
    pass


@dataclass(frozen=True)
class RunConfig:
    mode: Mode = "agentic"
    profile: str = "cloud"
    flags: dict[str, object] = field(default_factory=dict[str, object])
    ablation: str = "A0"


@dataclass(frozen=True)
class Ablation:
    id: str
    priority: Literal["must", "should", "specialist"]
    question: str
    apply: Callable[[RunConfig], RunConfig]


def _flags(**kv: object) -> Callable[[RunConfig], RunConfig]:
    return lambda c: replace(c, flags={**c.flags, **kv})


ABLATIONS: dict[str, Ablation] = {
    a.id: a
    for a in (
        Ablation("A0", "must", "Full system (reference)", lambda c: c),
        Ablation(
            "A1", "must", "No verifier: do fabricated rows get through?", _flags(verifier=False)
        ),
        Ablation("A2", "must", "No reviewer: effect on dangerous errors", _flags(reviewer=False)),
        Ablation(
            "A3",
            "should",
            "Reviewer model family (same / different / local)",
            _flags(reviewer_pin="different_family"),
        ),
        Ablation(
            "A4", "should", "Model does the arithmetic / dates / units", _flags(model_computes=True)
        ),
        Ablation("A5", "should", "Specialist-defined (see its DOC2 §S.10)", _flags(a5=True)),
        Ablation(
            "A6",
            "should",
            "Review everything (trigger_mode=review_everything)",
            _flags(trigger_mode="review_everything"),
        ),
        Ablation("A7", "should", "Specialist-defined sampling ablation", _flags(a7=True)),
        Ablation(
            "A8",
            "should",
            "Cloud vs private (deployment.compare_runs)",
            lambda c: replace(c, profile="private"),
        ),
        Ablation(
            "A9",
            "must",
            "Pipeline vs agentic over the same ToolSet",
            lambda c: replace(c, mode="pipeline"),
        ),
    )
}


def register_ablation(ablation: Ablation) -> None:
    """Tracks register specialist overlays (`A-LT1` ...); A0-A9 are fixed here."""
    if ablation.id in ABLATIONS:
        raise ValueError(f"ablation {ablation.id} is already defined")
    ABLATIONS[ablation.id] = ablation


def get_ablation(ablation_id: str) -> Ablation:
    try:
        return ABLATIONS[ablation_id]
    except KeyError:
        raise ValueError(f"unknown ablation {ablation_id}") from None
