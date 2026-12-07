"""LLM gateway, adapters, local-safe schema, two-step format (DOC3-overall §3.7).

The only package that imports a model SDK (`openai`) or creates a client for a model server.
"""

from amber.core.llm.capabilities import Capabilities
from amber.core.llm.checker import CheckerClient, CheckOutcome
from amber.core.llm.cost import CostTable
from amber.core.llm.egress_stub import StubEgressGuard
from amber.core.llm.errors import (
    EgressDenied,
    LlmError,
    ModelUnavailable,
    QuotaExceeded,
    SchemaInvalid,
)
from amber.core.llm.gateway import (
    REVIEWER_SAME_FAMILY_CHECK_ID,
    ChatResult,
    LlmCallContext,
    LLMGateway,
    ResolvedModel,
    ToolCallResult,
)
from amber.core.llm.gemini_search import GeminiSearchClient, WebSearchOutcome, WebSource
from amber.core.llm.local_safe import to_local_safe
from amber.core.llm.models import CostRow, ModelEntry, ModelsFile, load_models
from amber.core.llm.openai_compat import StreamChunk
from amber.core.llm.replay import RecordingTransport, ReplayMismatch, ReplayTransport

CheckResult = CheckOutcome
"""DOC4 A5 names `LLMGateway.check`'s return `CheckResult`; DOC3 CR-01 names it `CheckOutcome`."""

__all__ = [
    "REVIEWER_SAME_FAMILY_CHECK_ID",
    "Capabilities",
    "ChatResult",
    "CheckOutcome",
    "CheckResult",
    "CheckerClient",
    "CostRow",
    "CostTable",
    "EgressDenied",
    "GeminiSearchClient",
    "LLMGateway",
    "LlmCallContext",
    "LlmError",
    "ModelEntry",
    "ModelUnavailable",
    "ModelsFile",
    "QuotaExceeded",
    "RecordingTransport",
    "ReplayMismatch",
    "ReplayTransport",
    "ResolvedModel",
    "SchemaInvalid",
    "StreamChunk",
    "StubEgressGuard",
    "ToolCallResult",
    "WebSearchOutcome",
    "WebSource",
    "load_models",
    "to_local_safe",
]
