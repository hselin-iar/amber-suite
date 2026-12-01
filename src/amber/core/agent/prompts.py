"""Versioned prompt registry (DOC3-overall §3.6 `prompts.py`).

Prompts are files, `<prompt_id>.v<N>.md`, in a specialist's prompt directory. A prompt is never
edited in place: a change is a new version file. `prompt_version` (recorded on every `llm.call`
and in `Envelope.run.prompt_version`) names each prompt used with its version and content hash, so
a run can be traced to the exact text the model saw.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

__all__ = ["Prompt", "PromptNotFound", "PromptRegistry", "prompt_version"]

_FILE = re.compile(r"^(?P<id>[a-z][a-z0-9_]*)\.v(?P<version>[1-9][0-9]*)\.md$")
_ID = re.compile(r"^[a-z][a-z0-9_]*$")


class PromptNotFound(KeyError):
    pass


@dataclass(frozen=True)
class Prompt:
    prompt_id: str
    version: int
    text: str
    sha256: str

    @property
    def tag(self) -> str:
        """`<id>@v<N>#<sha8>`: the token logged as the prompt version."""
        return f"{self.prompt_id}@v{self.version}#{self.sha256[:8]}"


def _make(prompt_id: str, version: int, text: str) -> Prompt:
    return Prompt(prompt_id, version, text, hashlib.sha256(text.encode("utf-8")).hexdigest())


class PromptRegistry:
    """Prompts by id and version. Loaded from a directory, or registered in code (tests)."""

    def __init__(self, root: Path | None = None) -> None:
        self._prompts: dict[str, dict[int, Prompt]] = {}
        if root is not None:
            self.load_dir(root)

    def load_dir(self, root: Path) -> None:
        for path in sorted(root.glob("*.md")):
            match = _FILE.fullmatch(path.name)
            if match is None:
                raise ValueError(f"prompt file {path.name!r} is not named <id>.v<N>.md")
            self.register(match["id"], int(match["version"]), path.read_text(encoding="utf-8"))

    def register(self, prompt_id: str, version: int, text: str) -> Prompt:
        if not _ID.fullmatch(prompt_id):
            raise ValueError(f"prompt id {prompt_id!r} must match {_ID.pattern}")
        if version < 1:
            raise ValueError("prompt versions start at 1")
        prompt = _make(prompt_id, version, text)
        versions = self._prompts.setdefault(prompt_id, {})
        existing = versions.get(version)
        if existing is not None and existing.sha256 != prompt.sha256:
            raise ValueError(
                f"prompt {prompt_id} v{version} already registered with different text; "
                "a change is a new version"
            )
        versions[version] = prompt
        return prompt

    def get(self, prompt_id: str, version: int | None = None) -> Prompt:
        """A prompt at `version`, or its latest version."""
        versions = self._prompts.get(prompt_id)
        if not versions:
            raise PromptNotFound(prompt_id)
        if version is None:
            return versions[max(versions)]
        try:
            return versions[version]
        except KeyError:
            raise PromptNotFound(f"{prompt_id} v{version}") from None

    def ids(self) -> list[str]:
        return sorted(self._prompts)


def prompt_version(prompts: Iterable[Prompt]) -> str:
    """The run's `prompt_version`: sorted unique prompt tags joined by `+`; `n/a` when no
    prompt was used (code-only and pipeline-only runs)."""
    tags = sorted({p.tag for p in prompts})
    return "+".join(tags) if tags else "n/a"
