"""The one model adapter: the `openai` SDK with `base_url` per provider (DOC3-overall §3.7).

Serves cloud BYOK providers and llama-server alike. The HTTP client comes from the injected
`get_http_client(caller, purpose)`, so every request passes the egress guard. The SDK's own
retries are off: a failed call is reported, never retried here and never sent elsewhere.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

import openai

from amber.core.llm.egress_stub import GetHttpClient, egress_refusal
from amber.core.llm.errors import EgressDenied, ModelUnavailable, QuotaExceeded
from amber.core.llm.models import ModelEntry
from amber.core.llm.quota import note_quota
from amber.core.llm.replay import ReplayMismatch

__all__ = ["Completion", "OpenAICompatAdapter", "ToolCall"]

_NO_KEY = "sk-no-key"
"""llama-server ignores the key; the SDK refuses an empty one."""
_RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})
_QUOTA_STATUS = 429


def _retry_after_s(exc: openai.APIStatusError) -> float | None:
    """The provider's `Retry-After` (seconds form) when it is a non-negative number, else None."""
    raw = exc.response.headers.get("retry-after")
    try:
        seconds = float(raw) if raw is not None else None
    except ValueError:
        return None
    return seconds if seconds is not None and seconds >= 0 else None


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments_json: str
    arguments: dict[str, Any] | None
    """Parsed `arguments_json`; None when the model sent invalid JSON (the caller decides)."""
    extra_content: dict[str, Any] | None = None
    """Provider data the next turn must echo on this call (Gemini 3 `thought_signature`)."""


@dataclass(frozen=True)
class Completion:
    text: str | None
    """`content` only; never the reasoning text (DOC3-private_deployment E8)."""
    reasoning_text: str | None
    tool_calls: tuple[ToolCall, ...]
    model_id: str
    finish_reason: str | None
    tokens_in: int
    tokens_out: int


_THOUGHT_BLOCK = re.compile(r"\A\s*<thought>(.*?)</thought>\s*", re.DOTALL)


def _split_thought(text: str | None) -> tuple[str | None, str | None]:
    """`(content, thought)`: a closed `<thought>` block at the very start of `content` (Gemma on
    the Gemini API puts its reasoning there) is moved out, so validation reads the answer only.
    An unclosed block stays in the text and fails validation honestly."""
    if text is None:
        return None, None
    found = _THOUGHT_BLOCK.match(text)
    if found is None:
        return text, None
    return text[found.end() :], found.group(1).strip()


def _extra_content(call: Any) -> dict[str, Any] | None:
    """The SDK keeps unknown response fields in `model_extra`; `extra_content` carries Gemini's
    `thought_signature`."""
    extra: Any = getattr(call, "model_extra", None)
    if not isinstance(extra, Mapping):
        return None
    value: Any = cast(Mapping[str, Any], extra).get("extra_content")
    return cast(dict[str, Any], value) if isinstance(value, dict) and value else None


def _in_chain[E: BaseException](exc: BaseException, kind: type[E]) -> E | None:
    """The SDK wraps transport exceptions in APIConnectionError; find the original."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        if isinstance(current, kind):
            return current
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return None


def _parse_arguments(raw: str) -> dict[str, Any] | None:
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return cast(dict[str, Any], value) if isinstance(value, dict) else None


class OpenAICompatAdapter:
    def __init__(
        self, get_http_client: GetHttpClient, *, environ: Mapping[str, str] | None = None
    ) -> None:
        self._get_http_client = get_http_client
        self._environ = environ if environ is not None else os.environ

    def _api_key(self, entry: ModelEntry) -> str:
        if entry.api_key_env is None:
            return _NO_KEY
        key = self._environ.get(entry.api_key_env)
        if not key:
            raise ModelUnavailable(
                f"{entry.alias}: BYOK key env {entry.api_key_env} is not set", role=entry.alias
            )
        return key

    async def complete(
        self,
        entry: ModelEntry,
        *,
        messages: Sequence[Mapping[str, Any]],
        caller: str = "core",
        purpose: str = "llm.chat",
        tools: Sequence[Mapping[str, Any]] | None = None,
        response_format: Mapping[str, Any] | None = None,
        extra_body: Mapping[str, Any] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> Completion:
        api_key = self._api_key(entry)
        kwargs: dict[str, Any] = {"model": entry.model_id, "messages": list(messages)}
        if tools:
            kwargs["tools"] = list(tools)
        if response_format is not None:
            kwargs["response_format"] = dict(response_format)
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        if temperature is not None:
            kwargs["temperature"] = temperature
        if extra_body:
            kwargs["extra_body"] = dict(extra_body)

        async with self._get_http_client(caller, purpose) as http:
            client = openai.AsyncOpenAI(
                api_key=api_key,
                base_url=entry.base_url,
                http_client=cast(Any, http),  # the SDK accepts an httpx.AsyncClient (checked, A5)
                max_retries=0,
            )
            completions: Any = client.chat.completions  # kwargs are built above, not typed
            try:
                response: Any = await completions.create(**kwargs)
            except openai.APIStatusError as exc:
                if exc.status_code == _QUOTA_STATUS:
                    hit = QuotaExceeded(
                        f"{entry.alias}: {entry.provider} answered HTTP {exc.status_code}",
                        role=entry.alias,
                        retry_after_s=_retry_after_s(exc),
                    )
                    note_quota(hit)
                    raise hit from exc
                raise ModelUnavailable(
                    f"{entry.alias}: {entry.provider} answered HTTP {exc.status_code}",
                    role=entry.alias,
                    retryable=exc.status_code in _RETRYABLE_STATUS,
                ) from exc
            except openai.APIConnectionError as exc:  # includes APITimeoutError
                mismatch = _in_chain(exc, ReplayMismatch)
                if mismatch is not None:
                    raise mismatch from None  # a test fixture problem, not an outage
                blocked = egress_refusal(exc)
                if blocked is not None:
                    raise EgressDenied(str(blocked), role=entry.alias) from exc
                raise ModelUnavailable(
                    f"{entry.alias}: {entry.provider} unreachable", role=entry.alias, retryable=True
                ) from exc
            except PermissionError as exc:
                if egress_refusal(exc) is None:
                    raise
                raise EgressDenied(str(exc), role=entry.alias) from exc
        return self._completion(entry, response)

    @staticmethod
    def _completion(entry: ModelEntry, response: Any) -> Completion:
        if not response.choices:
            raise ModelUnavailable(f"{entry.alias}: empty choices", role=entry.alias)
        choice = response.choices[0]
        message = choice.message
        calls: list[ToolCall] = []
        for call in message.tool_calls or ():
            function = getattr(call, "function", None)
            if function is None:
                continue
            raw = cast(str, function.arguments or "")
            calls.append(
                ToolCall(call.id, function.name, raw, _parse_arguments(raw), _extra_content(call))
            )
        usage = response.usage
        text, thought = _split_thought(message.content)
        return Completion(
            text=text,
            reasoning_text=getattr(message, "reasoning_content", None) or thought,
            tool_calls=tuple(calls),
            model_id=response.model or entry.model_id,
            finish_reason=choice.finish_reason,
            tokens_in=usage.prompt_tokens if usage else 0,
            tokens_out=usage.completion_tokens if usage else 0,
        )
