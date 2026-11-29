from dataclasses import dataclass
from typing import Any

from amber.specialists.compliance.rules.ids import RULE_IDS


RULE_ORDER = RULE_IDS


@dataclass(frozen=True)
class RulePack:
    rule_order: tuple[str, ...]
    config: dict[str, Any]


def build_rule_pack(cfg: dict[str, Any]) -> RulePack:
    if not cfg.get("version"):
        raise ValueError("compliance rule pack requires a version")
    return RulePack(rule_order=RULE_ORDER, config=dict(cfg))