"""Smoke-test prompt loader and template renderer (DOC3-private_deployment §P.4)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from amber.core.agent import Prompt, PromptRegistry

__all__ = [
    "PROMPTS_DIR",
    "SMOKE_PROMPTS",
    "STEP1_ID",
    "STEP2_ID",
    "fill",
    "prompt_messages",
    "section",
    "slots",
]

PROMPTS_DIR = Path(__file__).parent
STEP1_ID = "smoke_step1_extract"
STEP2_ID = "smoke_step2_format"

_SECTION = re.compile(r"^=== ([A-Z_]+) ===$", re.MULTILINE)
_SLOT = re.compile(r"\{([a-z_]+)\}")


def _load_prompts() -> PromptRegistry:
    registry = PromptRegistry()
    files = {
        STEP1_ID: (1, PROMPTS_DIR / "smoke_step1_extract_v1.md"),
        STEP2_ID: (1, PROMPTS_DIR / "smoke_step2_format_v1.md"),
    }
    for pid, (ver, path) in files.items():
        registry.register(pid, ver, path.read_text(encoding="utf-8"))
    return registry


SMOKE_PROMPTS = _load_prompts()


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
    """Replace each `{slot}` by its value; every slot must be present."""
    missing = slots(text) - set(values)
    if missing:
        raise KeyError(f"prompt slots not filled: {sorted(missing)}")
    return _SLOT.sub(lambda m: str(values[m.group(1)]), text)


def prompt_messages(
    prompt_id: str, values: Mapping[str, object]
) -> tuple[list[dict[str, str]], str]:
    """Return `([system, user], prompt_version_tag)` for `LLMGateway.chat`."""
    prompt = SMOKE_PROMPTS.get(prompt_id)
    sys_text = section(prompt, "SYSTEM").replace("{{", "{").replace("}}", "}")
    user_text = fill(section(prompt, "USER"), values)
    return (
        [
            {"role": "system", "content": sys_text},
            {"role": "user", "content": user_text},
        ],
        prompt.tag,
    )


def format_fields_block(fields: Sequence[tuple[str, str]]) -> str:
    return "\n".join(f"- {name}: {desc}" for name, desc in fields)


def format_pages_block(pages: Sequence[tuple[int, str]]) -> str:
    blocks = [f"<<DOC_PAGE page={page}>>\n{text}\n<<END_DOC_PAGE>>" for page, text in pages]
    return "\n\n".join(blocks)
