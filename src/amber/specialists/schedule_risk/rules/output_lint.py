"""Output linters SR-19 (forbidden wording) and SR-8 (delay attribution guard)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from amber.core.contract.tasks.schedule_risk import RiskClass
from amber.specialists.schedule_risk.config import rulepack_value
from amber.specialists.schedule_risk.ids import SR_8, SR_19
from amber.specialists.schedule_risk.models import CheckRecord, RuleOutcome
from amber.specialists.schedule_risk.vocabulary import FORBIDDEN_TERMS

__all__ = ["LintOutcome", "check_sr_8", "check_sr_19"]

_DELAY_CLAIM_RE = re.compile(
    r"\bwill\s+delay\s+(?:the\s+)?project\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LintOutcome:
    cleaned_text: str
    rule_outcome: RuleOutcome
    downgrade_to_cannot_determine: bool = False


def _forbidden_terms(rulepack: Mapping[str, Any] | None) -> tuple[str, ...]:
    if rulepack is None:
        return FORBIDDEN_TERMS
    configured = rulepack_value(rulepack, "vocabulary", "forbidden", default=None)
    if isinstance(configured, Sequence) and not isinstance(configured, (str, bytes)):
        return tuple(str(t) for t in cast(Sequence[Any], configured))
    return FORBIDDEN_TERMS


def check_sr_19(
    text: str,
    rulepack: Mapping[str, Any] | None = None,
    *,
    location: str = "output",
) -> LintOutcome:
    """Drop sentences containing forbidden approval/forensic terms (DOC3 §P.3.6 SR-19)."""
    terms = _forbidden_terms(rulepack)
    if not text.strip():
        return LintOutcome(
            cleaned_text=text,
            rule_outcome=RuleOutcome(
                rule_id=SR_19,
                checks=(CheckRecord(SR_19, "pass", location, "Empty text clean"),),
            ),
        )
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    kept: list[str] = []
    hits: list[str] = []
    for sentence in sentences:
        lowered = sentence.casefold()
        matched = [term for term in terms if term.casefold() in lowered]
        if matched:
            hits.extend(matched)
        else:
            kept.append(sentence)
    cleaned = " ".join(kept) if kept else "Facts as read; output sentence removed by SR-19 linter."
    if hits:
        return LintOutcome(
            cleaned_text=cleaned,
            rule_outcome=RuleOutcome(
                rule_id=SR_19,
                checks=(
                    CheckRecord(
                        SR_19,
                        "fail",
                        location,
                        f"Dropped sentence matching forbidden term: {', '.join(sorted(set(hits)))}",
                    ),
                ),
                metadata={"dropped_terms": tuple(sorted(set(hits)))},
            ),
        )
    return LintOutcome(
        cleaned_text=text,
        rule_outcome=RuleOutcome(
            rule_id=SR_19,
            checks=(CheckRecord(SR_19, "pass", location, "No forbidden terms"),),
        ),
    )


def check_sr_8(
    statement: str,
    *,
    has_finish_effect: bool,
    location: str = "statement",
) -> LintOutcome:
    """Block 'will delay the project' statements lacking finish_effect + driving path (SR-8)."""
    if _DELAY_CLAIM_RE.search(statement) and not has_finish_effect:
        cleaned = _DELAY_CLAIM_RE.sub(
            "cannot be determined to delay project finish from verified CPM path",
            statement,
        )
        return LintOutcome(
            cleaned_text=cleaned,
            rule_outcome=RuleOutcome(
                rule_id=SR_8,
                checks=(
                    CheckRecord(
                        SR_8,
                        "fail",
                        location,
                        (
                            "SR-8 blocked unverified finish-delay claim; class -> "
                            f"{RiskClass.cannot_determine.value}"
                        ),
                    ),
                ),
                metadata={"class_override": RiskClass.cannot_determine.value},
            ),
            downgrade_to_cannot_determine=True,
        )
    return LintOutcome(
        cleaned_text=statement,
        rule_outcome=RuleOutcome(
            rule_id=SR_8,
            checks=(CheckRecord(SR_8, "pass", location, "Delay attribution verified or absent"),),
        ),
    )
