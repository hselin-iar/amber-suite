"""Optional OpenTelemetry export of run events (DOC3-overall §3.9; semconv-genai v0.1.0 mapping).

Off by default and never on in a `private` profile (no telemetry leaves the box). The mapping is
pure: `genai_attributes(event)` turns an `llm.call` into the GenAI semantic-convention attribute
set (ids and numbers only, never text). `exporter_for(profile, sink)` returns a callable for the
event log hook, or None when export is disabled. The sink is supplied by the deployment (A12); no
OpenTelemetry SDK is imported here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from amber.core.contract.events import RunEvent
from amber.core.specialist import ProfileView

__all__ = ["OTEL_FLAG", "SpanSink", "exporter_for", "genai_attributes"]

OTEL_FLAG = "otel_export"
"""`ProfileView.flags[OTEL_FLAG] = True` turns export on (never honoured in `private`)."""

SpanSink = Callable[[str, Mapping[str, Any]], None]


def genai_attributes(event: RunEvent) -> dict[str, Any] | None:
    """GenAI attributes for an `llm.call` event; None for every other kind."""
    if event.kind != "llm.call":
        return None
    p = event.payload
    attrs: dict[str, Any] = {
        "gen_ai.operation.name": "chat",
        "gen_ai.system": p["provider"],
        "gen_ai.request.model": p["model_id"],
        "gen_ai.response.model": p.get("response_model") or p["model_id"],
        "gen_ai.usage.input_tokens": int(p["tokens_in"]),
        "gen_ai.usage.output_tokens": int(p["tokens_out"]),
        "amber.run_id": event.run_id,
        "amber.role": p["role"],
        "amber.location": p["location"],
        "amber.call_id": p["call_id"],
    }
    if p.get("finish_reason") is not None:
        attrs["gen_ai.response.finish_reasons"] = [p["finish_reason"]]
    if p.get("error_type") is not None:
        attrs["error.type"] = p["error_type"]
    return attrs


def exporter_for(profile: ProfileView, sink: SpanSink) -> Callable[[RunEvent], None] | None:
    if profile.kind == "private" or profile.flags.get(OTEL_FLAG) is not True:
        return None

    def export(event: RunEvent) -> None:
        attrs = genai_attributes(event)
        if attrs is not None:
            sink(f"chat {attrs['gen_ai.request.model']}", attrs)

    return export
