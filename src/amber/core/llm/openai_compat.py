"""The one model adapter: the `openai` SDK with `base_url` per provider (DOC3-overall §3.7).

Serves cloud BYOK providers and llama-server alike. The HTTP client comes from the injected
`get_http_client(caller, purpose)`, so every request passes the egress guard. The SDK's own
retries are off: a failed call is reported, never retried here and never sent elsewhere.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast
from urllib.parse import urlsplit

import openai

from amber.core.llm.egress_stub import GetHttpClient, egress_refusal
from amber.core.llm.errors import EgressDenied, ModelUnavailable, QuotaExceeded
from amber.core.llm.models import ModelEntry
from amber.core.llm.quota import note_quota
from amber.core.llm.replay import ReplayMismatch

__all__ = ["Completion", "OpenAICompatAdapter", "StreamChunk", "ToolCall"]

_NO_KEY = "sk-no-key"
"""llama-server ignores the key; the SDK refuses an empty one."""
_RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})
_QUOTA_STATUS = 429


def byok_key(
    entry: ModelEntry, environ: Mapping[str, str], primary_hosts: frozenset[str]
) -> str | None:
    """The entry's key. A reviewer without its own key borrows the primary's only when it calls
    the primary's host: a key is never sent to another provider."""
    if entry.api_key_env is None:
        return None
    key = environ.get(entry.api_key_env)
    if (
        not key
        and entry.api_key_env == "AMBER_REVIEWER_API_KEY"
        and urlsplit(entry.base_url).hostname in primary_hosts
    ):
        key = environ.get("AMBER_PRIMARY_API_KEY")
    return key or None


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
class StreamChunk:
    kind: Literal["text", "thought"]
    text: str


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
    time_to_first_chunk_ms: int | None = None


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
        self,
        get_http_client: GetHttpClient,
        *,
        environ: Mapping[str, str] | None = None,
        primary_hosts: frozenset[str] = frozenset(),
    ) -> None:
        self._get_http_client = get_http_client
        self._environ = environ if environ is not None else os.environ
        self._primary_hosts = primary_hosts

    def _api_key(self, entry: ModelEntry) -> str:
        if entry.api_key_env is None:
            return _NO_KEY
        key = byok_key(entry, self._environ, self._primary_hosts)
        if not key:
            raise ModelUnavailable(
                f"{entry.alias}: BYOK key env {entry.api_key_env} is not set", role=entry.alias
            )
        return key

    @staticmethod
    def _build_kwargs(
        entry: ModelEntry,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None,
        response_format: Mapping[str, Any] | None,
        extra_body: Mapping[str, Any] | None,
        max_tokens: int | None,
        temperature: float | None,
        stream: bool,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"model": entry.model_id, "messages": list(messages)}
        if stream:
            kwargs["stream"] = True
            kwargs["stream_options"] = {"include_usage": True}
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
        return kwargs

    @staticmethod
    def _translate_sdk_error(entry: ModelEntry, exc: BaseException) -> None:
        if isinstance(exc, openai.APIStatusError):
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
        if isinstance(exc, openai.APIConnectionError):
            mismatch = _in_chain(exc, ReplayMismatch)
            if mismatch is not None:
                raise mismatch from None
            blocked = egress_refusal(exc)
            if blocked is not None:
                raise EgressDenied(str(blocked), role=entry.alias) from exc
            raise ModelUnavailable(
                f"{entry.alias}: {entry.provider} unreachable", role=entry.alias, retryable=True
            ) from exc
        if isinstance(exc, PermissionError) and egress_refusal(exc) is not None:
            raise EgressDenied(str(exc), role=entry.alias) from exc
        if isinstance(exc, openai.APIError):  # an `error` event inside a stream
            raise ModelUnavailable(
                f"{entry.alias}: {entry.provider} stream failed", role=entry.alias, retryable=True
            ) from exc
        raise exc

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
        kwargs = self._build_kwargs(
            entry,
            messages,
            tools=tools,
            response_format=response_format,
            extra_body=extra_body,
            max_tokens=max_tokens,
            temperature=temperature,
            stream=False,
        )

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
            except (openai.APIStatusError, openai.APIConnectionError, PermissionError) as exc:
                self._translate_sdk_error(entry, exc)
                raise  # unreachable: _translate_sdk_error always raises
        return self._completion(entry, response)

    async def stream_complete(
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
    ) -> AsyncIterator[StreamChunk | Completion]:
        """Stream deltas from `completions.create(stream=True)`, ending with `Completion`."""
        api_key = self._api_key(entry)
        kwargs = self._build_kwargs(
            entry,
            messages,
            tools=tools,
            response_format=response_format,
            extra_body=extra_body,
            max_tokens=max_tokens,
            temperature=temperature,
            stream=True,
        )

        started = time.monotonic()
        first_chunk_ms: int | None = None
        text_parts: list[str] = []
        reasoning_parts: list[str] = []
        tc_slots: list[dict[str, Any]] = []
        tc_by_id: dict[str, int] = {}
        tc_by_index: dict[int, int] = {}
        model_id = entry.model_id
        finish_reason: str | None = None
        tokens_in = 0
        tokens_out = 0
        # Buffer only if stream begins with "<thought>" until "</thought>" closes
        thought_buf: str | None = None
        checking_prefix = True

        async with self._get_http_client(caller, purpose) as http:
            client = openai.AsyncOpenAI(
                api_key=api_key,
                base_url=entry.base_url,
                http_client=cast(Any, http),
                max_retries=0,
            )
            completions: Any = client.chat.completions
            try:
                stream: Any = await completions.create(**kwargs)
                async for chunk in stream:
                    if getattr(chunk, "model", None):
                        model_id = str(chunk.model)
                    usage = getattr(chunk, "usage", None)
                    if usage is not None:
                        tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0)
                        tokens_out = int(getattr(usage, "completion_tokens", 0) or 0)
                    choices = getattr(chunk, "choices", None) or ()
                    if not choices:
                        continue
                    c0 = choices[0]
                    if getattr(c0, "finish_reason", None):
                        finish_reason = str(c0.finish_reason)
                    delta = getattr(c0, "delta", None)
                    if delta is None:
                        continue
                    r_delta = getattr(delta, "reasoning_content", None)
                    if isinstance(r_delta, str) and r_delta:
                        if first_chunk_ms is None:
                            first_chunk_ms = round((time.monotonic() - started) * 1000)
                        reasoning_parts.append(r_delta)
                        yield StreamChunk(kind="thought", text=r_delta)
                    c_delta = getattr(delta, "content", None)
                    if isinstance(c_delta, str) and c_delta:
                        if first_chunk_ms is None:
                            first_chunk_ms = round((time.monotonic() - started) * 1000)
                        text_parts.append(c_delta)
                        if checking_prefix:
                            thought_buf = (thought_buf or "") + c_delta
                            stripped = thought_buf.lstrip()
                            if "<thought>".startswith(stripped):
                                continue
                            if stripped.startswith("<thought>"):
                                close = stripped.find("</thought>")
                                if close == -1:
                                    continue
                                checking_prefix = False
                                thought_inner = stripped[len("<thought>") : close].strip()
                                if thought_inner:
                                    yield StreamChunk(kind="thought", text=thought_inner)
                                rest = stripped[close + len("</thought>") :].lstrip()
                                if rest:
                                    yield StreamChunk(kind="text", text=rest)
                                thought_buf = None
                            else:
                                checking_prefix = False
                                out_chunk = thought_buf
                                thought_buf = None
                                yield StreamChunk(kind="text", text=out_chunk)
                        else:
                            yield StreamChunk(kind="text", text=c_delta)
                    for tc in getattr(delta, "tool_calls", None) or ():
                        if first_chunk_ms is None:
                            first_chunk_ms = round((time.monotonic() - started) * 1000)
                        tc_id = str(getattr(tc, "id", None) or "")
                        raw_idx = getattr(tc, "index", None)
                        if tc_id and tc_id in tc_by_id:
                            slot_pos = tc_by_id[tc_id]
                        elif tc_id:
                            slot_pos = len(tc_slots)
                            tc_slots.append({"id": tc_id, "name": "", "args": [], "extra": None})
                            tc_by_id[tc_id] = slot_pos
                            if raw_idx is not None:
                                tc_by_index[int(raw_idx)] = slot_pos
                        else:
                            idx_key = int(raw_idx) if raw_idx is not None else len(tc_slots) - 1
                            if idx_key in tc_by_index:
                                slot_pos = tc_by_index[idx_key]
                            elif tc_slots:
                                slot_pos = len(tc_slots) - 1
                            else:
                                slot_pos = len(tc_slots)
                                tc_slots.append({"id": "", "name": "", "args": [], "extra": None})
                                if raw_idx is not None:
                                    tc_by_index[int(raw_idx)] = slot_pos
                        slot = tc_slots[slot_pos]
                        fn = getattr(tc, "function", None)
                        if fn is not None:
                            if getattr(fn, "name", None):
                                slot["name"] += str(fn.name)
                            if getattr(fn, "arguments", None):
                                slot["args"].append(str(fn.arguments))
                        ex = _extra_content(tc)
                        if ex is not None:
                            slot["extra"] = ex
            except (openai.APIError, PermissionError) as exc:
                try:
                    self._translate_sdk_error(entry, exc)
                except ModelUnavailable as unavailable:
                    # a retry after output has reached the caller would repeat it
                    if first_chunk_ms is not None:
                        unavailable.retryable = False
                    raise

        if checking_prefix and thought_buf:
            # Stream ended before </thought> closed: emit buffered text as-is.
            yield StreamChunk(kind="text", text=thought_buf)

        raw_text = "".join(text_parts) if text_parts else None
        clean_text, thought_split = _split_thought(raw_text)
        calls = tuple(
            ToolCall(
                id=slot["id"] or f"call_{idx}",
                name=slot["name"],
                arguments_json="".join(slot["args"]),
                arguments=_parse_arguments("".join(slot["args"])),
                extra_content=slot["extra"],
            )
            for idx, slot in enumerate(tc_slots)
            if slot["name"]
        )
        if not clean_text and not calls and not reasoning_parts:
            raise ModelUnavailable(f"{entry.alias}: empty streamed completion", role=entry.alias)
        yield Completion(
            text=clean_text,
            reasoning_text="".join(reasoning_parts) or thought_split,
            tool_calls=calls,
            model_id=model_id,
            finish_reason=finish_reason,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            time_to_first_chunk_ms=first_chunk_ms,
        )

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
