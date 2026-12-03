"""Reviewer prompt files (DOC3-RC §P.4), loaded through `core/agent/prompts.PromptRegistry`.

Each file has a `=== SYSTEM ===` section (procedure plus the shared forbidden list) and a
`=== USER ===` template; `rv_core` adds `=== STATEMENTS_ONLY ===`, the system text of the second
trial (RC-17). Templates take slots in braces (`{statements}`, `{item}`, ...): rubric statements
and every number are injected at run time, never written in a prompt file. Slots are replaced by
name, so braces inside span text are left alone.

`PROMPTS` holds the files as written (their tags name the exact text); `SYSTEM_PROMPTS` holds the
system sections under the same ids, for the agentic loop's phase prompts (`AgentSpec.prompts`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

from amber.core.agent import Prompt, PromptRegistry
from amber.specialists.reviewer.ids import RATIONALE_MAX_WORDS

__all__ = [
    "CONSISTENCY",
    "CORE",
    "CORE_LOCAL",
    "FORMAT",
    "MEMO",
    "PAIRWISE",
    "PROMPTS",
    "PROMPT_DIR",
    "SYSTEM_PROMPTS",
    "fill",
    "section",
    "slots",
]

PROMPT_DIR = Path(__file__).parent
CORE, CORE_LOCAL, FORMAT = "rv_core", "rv_core_local", "rv_format"
PAIRWISE, CONSISTENCY, MEMO = "rv_pairwise", "rv_consistency", "rv_memo"

_SECTION = re.compile(r"^=== ([A-Z_]+) ===$", re.MULTILINE)
_SLOT = re.compile(r"\{([a-z_]+)\}")

PROMPTS = PromptRegistry(PROMPT_DIR)


def section(prompt: Prompt, name: str) -> str:
    """The text of one `=== NAME ===` section (stripped)."""
    parts = _SECTION.split(prompt.text)
    found = dict(zip(parts[1::2], parts[2::2], strict=True))
    if name not in found:
        raise KeyError(f"{prompt.tag} has no section {name}")
    return found[name].strip()


def slots(text: str) -> set[str]:
    return set(_SLOT.findall(text))


def fill(text: str, values: Mapping[str, object]) -> str:
    """Replace each `{slot}` by its value; every slot must be given (no silent blanks)."""
    missing = slots(text) - set(values)
    if missing:
        raise KeyError(f"prompt slots not filled: {sorted(missing)}")
    return _SLOT.sub(lambda m: str(values[m.group(1)]), text)


SYSTEM_PROMPTS = PromptRegistry()
for _id in PROMPTS.ids():
    _p = PROMPTS.get(_id)
    SYSTEM_PROMPTS.register(
        _id, _p.version, fill(section(_p, "SYSTEM"), {"rationale_words": RATIONALE_MAX_WORDS})
    )
