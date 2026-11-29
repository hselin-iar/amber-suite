"""Fake `checker` service (MiniCheck stand-in) for core/llm and the reviewer's integration tests.

Speaks the service's wire format (DOC3-private_deployment §P.3.11):
`POST /v1/check {claim, evidence_text} -> {label: "supported"|"unsupported", score}`.
It is an `httpx.MockTransport` handler, so it never opens a socket. The verdict is a
deterministic token-overlap rule, not a model: `supported` when every content word of the
claim occurs in the evidence text. Tests can pin answers per claim with `answers`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, cast

import httpx

__all__ = ["FakeChecker"]

_WORD = re.compile(r"[a-z0-9]+(?:\.[0-9]+)?")
_STOP = frozenset({"a", "an", "the", "of", "to", "is", "are", "and", "or", "in", "on", "for"})


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


@dataclass
class FakeChecker:
    """Deterministic checker. `down=True` refuses connections like a stopped container."""

    answers: dict[str, tuple[str, float]] = field(default_factory=dict[str, tuple[str, float]])
    requests: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    down: bool = False

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("connection refused", request=request)
        if request.method != "POST" or request.url.path != "/v1/check":
            return httpx.Response(404, json={"error": "not found"})
        body = cast(dict[str, Any], json.loads(request.content))
        claim, evidence = body.get("claim"), body.get("evidence_text")
        if not isinstance(claim, str) or not isinstance(evidence, str):
            return httpx.Response(422, json={"error": "claim and evidence_text are required"})
        self.requests.append(body)
        if claim in self.answers:
            label, score = self.answers[claim]
        else:
            claim_words = _words(claim)
            overlap = len(claim_words & _words(evidence)) / max(len(claim_words), 1)
            label, score = ("supported" if overlap == 1.0 else "unsupported"), round(overlap, 4)
        return httpx.Response(200, json={"label": label, "score": score})
