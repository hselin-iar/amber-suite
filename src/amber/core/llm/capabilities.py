"""Per-provider capability block (DOC3-overall §3.7): what the gateway may ask of a provider."""

from __future__ import annotations

from pydantic import Field

from amber.core.contract.base import StrictModel

__all__ = ["Capabilities"]


class Capabilities(StrictModel):
    """One block per provider in `config/models.yaml` `capabilities:`."""

    json_schema: bool
    """Honours `response_format: json_schema`. False: the gateway asks for `json_object`."""
    tools: bool
    """Native tool calls. False: the agent loop uses "JSON action" (DOC3-private_deployment E21)."""
    logprobs: bool
    vision: bool
    max_context: int = Field(ge=512)
    reasoning: bool
    """Returns `reasoning_content` apart from `content`; validation reads `content` only."""
    basis: str = Field(min_length=1)
