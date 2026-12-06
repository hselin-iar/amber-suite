"""Smoke protocol lock & local-safe schema gate (DOC3-private §P.3.13, §P.4, §P.11 row 15)."""

from __future__ import annotations

import json
import re

from amber.core.llm.local_safe import lint, to_local_safe
from amber.deployment.smoke.prompts import PROMPTS_DIR, SMOKE_PROMPTS
from amber.deployment.smoke.protocol import (
    CANDIDATES_PATH,
    PROTOCOL_LOCK,
    PROTOCOL_PATH,
    committed_hash,
    current_hash,
    load_candidates,
    load_protocol,
    load_smoke_cases,
)
from tests.gates._scan import REPO_ROOT

SMOKE_SCHEMA = REPO_ROOT / "schemas" / "local" / "smoke_extraction.json"
FORBIDDEN_WORDS = (
    "approved",
    "equivalent",
    "qualified",
    "licensed",
    "guaranteed",
    "certified",
    "compliant",
    "secure",
    "air-gapped",
)


def test_smoke_schema_is_flat_and_local_safe() -> None:
    schema = json.loads(SMOKE_SCHEMA.read_text(encoding="utf-8"))
    assert lint(schema) == []
    assert to_local_safe(schema) == schema
    dumped = json.dumps(schema).lower()
    assert "$defs" not in dumped
    assert "anyof" not in dumped
    assert "confidence" not in dumped
    for word in FORBIDDEN_WORDS:
        assert not re.search(rf"\b{re.escape(word)}\b", dumped), (
            f"forbidden word {word!r} in schema"
        )


def test_smoke_prompts_have_required_rules_and_no_forbidden_words() -> None:
    names = sorted(p.name for p in PROMPTS_DIR.glob("*.md"))
    assert names == ["smoke_step1_extract_v1.md", "smoke_step2_format_v1.md"]
    assert set(SMOKE_PROMPTS.ids()) == {"smoke_step1_extract", "smoke_step2_format"}
    for pid in SMOKE_PROMPTS.ids():
        text = SMOKE_PROMPTS.get(pid).text
        low = text.lower()
        assert "found: false" in low
        assert "confidence" not in low
        for word in FORBIDDEN_WORDS:
            # Check none of the forbidden judgment words appear anywhere in the prompt.
            assert not re.search(rf"\b{re.escape(word)}\b", low), (
                f"forbidden word {word!r} in smoke prompt {pid}"
            )


def test_smoke_protocol_and_10_cases_structure() -> None:
    proto, digest = load_protocol(PROTOCOL_PATH)
    assert digest.startswith("sha256:")
    cases = load_smoke_cases(PROTOCOL_PATH, proto)
    assert len(cases) == 10
    domains = [c.domain for c in cases]
    assert domains.count("compliance") == 5
    assert domains.count("bid_leveling") == 3
    assert domains.count("lead_time") == 2
    assert sum(1 for c in cases if not c.answerable) >= 2
    # Protocol lock is not committed until Nilesh decides the candidates; if present, it must match.
    locked = committed_hash(PROTOCOL_LOCK)
    if locked is not None:
        assert locked == current_hash(PROTOCOL_PATH)


def test_smoke_candidates_file_matches_fetch_weights_contract() -> None:
    file_obj = load_candidates(CANDIDATES_PATH)
    ids = {c.id for c in file_obj.candidates}
    assert {"C1-8gb", "C1-12gb", "C2-12gb", "C3a-8gb", "C3b-12gb", "stretch"} <= ids
    for c in file_obj.candidates:
        assert c.licence == "Apache-2.0"
        assert "/" in c.repo
        assert c.file.endswith(".gguf")


def test_smoke_candidates_are_pinned_to_a_commit_and_a_file_hash() -> None:
    """Pinned 6 Dec from the public Hugging Face listing; a placeholder is refused at download."""
    for c in load_candidates(CANDIDATES_PATH).candidates:
        assert not c.is_placeholder, c.id
        assert re.fullmatch(r"[0-9a-f]{40}", c.revision), c.id
        assert c.sha256 is not None
        assert re.fullmatch(r"[0-9a-f]{64}", c.sha256), c.id
