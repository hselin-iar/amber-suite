"""Client of the `checker` CPU service (MiniCheck-Flan-T5-L), V5 support (DOC3-overall §3.7).

Wire format (DOC3-private_deployment §P.3.11): `POST {base_url}/v1/check {claim, evidence_text}
-> {label: "supported"|"unsupported", score}`. Reached only through `LLMGateway.check`
(CR-DOC3-reviewer_challenger-01), inside a `call_context` with purpose `checker.check`.
"""

from __future__ import annotations

from typing import Literal

import httpx
from pydantic import Field, ValidationError

from amber.core.contract.base import OpenModel
from amber.core.llm.egress_stub import GetHttpClient, egress_refusal
from amber.core.llm.errors import EgressDenied, ModelUnavailable
from amber.core.llm.models import ModelEntry

__all__ = ["CheckOutcome", "CheckerClient"]

PURPOSE = "checker.check"


class CheckOutcome(OpenModel):
    """`CheckOutcome{label, score}` of CR-DOC3-reviewer_challenger-01 (DOC4: CheckResult)."""

    label: Literal["supported", "unsupported"]
    score: float = Field(ge=0.0, le=1.0)


class CheckerClient:
    def __init__(self, get_http_client: GetHttpClient) -> None:
        self._get_http_client = get_http_client

    async def check(
        self, entry: ModelEntry, claim: str, evidence_text: str, *, caller: str
    ) -> CheckOutcome:
        url = entry.base_url.rstrip("/") + "/v1/check"
        async with self._get_http_client(caller, PURPOSE) as http:
            try:
                response = await http.post(
                    url, json={"claim": claim, "evidence_text": evidence_text}
                )
            except PermissionError as exc:
                if egress_refusal(exc) is None:
                    raise
                raise EgressDenied(str(exc), role=entry.alias) from exc
            except httpx.TransportError as exc:
                blocked = egress_refusal(exc)
                if blocked is not None:  # the socket hook's refusal, wrapped by httpcore
                    raise EgressDenied(str(blocked), role=entry.alias) from exc
                raise ModelUnavailable(
                    "checker: service unreachable", role=entry.alias, retryable=True
                ) from exc
        if response.status_code != 200:
            raise ModelUnavailable(
                f"checker: HTTP {response.status_code}",
                role=entry.alias,
                retryable=response.status_code >= 500,
            )
        try:
            return CheckOutcome.model_validate_json(response.content)
        except ValidationError as exc:
            raise ModelUnavailable("checker: malformed answer", role=entry.alias) from exc
