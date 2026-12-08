"""LLMGateway: `chat(role, messages, tools?, response_schema?, ctx) -> ChatResult` (§3.7).

Invariants (DOC3-overall §3.7):
1. The profile, never the code, picks LOCAL vs CLOUD: one entry per alias per profile, no
   fallback list exists, so there is nothing to reroute to.
2. A LOCAL alias that is down raises `ModelUnavailable` (MODEL_UNAVAILABLE) and is never sent
   to cloud.
3. Every request runs inside `call_context` on a client from `get_http_client`, so it passes
   `egress.check()` (a stub until A12 row 7).
4. In cloud, `reviewer` must differ from `strong` in provider or family; otherwise
   `reviewer_same_family` is true and `checks_run()` carries a warning.
5. Confidence is never read from model text: `ChatResult` has no confidence field and a response
   schema that asks the model for one is refused.

Specialists reach this only as `ctx.llm` (RunContext L-10) and name role aliases only.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import os
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol, cast
from urllib.parse import urlsplit

from pydantic import BaseModel, ValidationError

from amber.core.contract.base import OpenModel
from amber.core.contract.envelope import CheckRun
from amber.core.contract.events import LlmCallPayload, LlmStartedPayload, TraceBlobRef
from amber.core.contract.registries import DataClass, RoleAlias
from amber.core.llm.checker import CheckerClient, CheckOutcome
from amber.core.llm.cost import CostTable
from amber.core.llm.egress_stub import (
    CallContextFn,
    GetHttpClient,
    call_context,
    stub_http_client_factory,
)
from amber.core.llm.errors import LlmError, ModelUnavailable, QuotaExceeded, SchemaInvalid
from amber.core.llm.gemini_search import GeminiSearchClient, WebSearchOutcome
from amber.core.llm.local_safe import post_validate, to_local_safe
from amber.core.llm.models import Location, ModelEntry, ModelsFile
from amber.core.llm.openai_compat import Completion, OpenAICompatAdapter, StreamChunk
from amber.core.llm.two_step import (
    FORMAT_EXTRA_BODY_LOCAL,
    format_messages,
    json_schema_format,
    repair_messages,
    schema_instruction,
    unfenced,
)

__all__ = [
    "REVIEWER_SAME_FAMILY_CHECK_ID",
    "ChatResult",
    "LLMGateway",
    "LlmCallContext",
    "ResolvedModel",
    "ToolCallResult",
]

REVIEWER_SAME_FAMILY_CHECK_ID = "LLM_REVIEWER_SAME_FAMILY"
"""`checks_run` id of the §3.7 invariant-4 warning."""

_LOG = logging.getLogger(__name__)

RETRY_BASE_S = 2.0
"""First backoff before a retried 5xx or connection failure; doubles per attempt."""
RETRY_CAP_S = 30.0
"""Longest wait before a retry (backoff cap, and the largest `Retry-After` honoured)."""

_CONFIDENCE_KEYS = frozenset({"confidence"})
_CHANNEL = "core.llm"
_CALL_KIND = "model"


# --- results ------------------------------------------------------------------------------------


class ResolvedModel(OpenModel):
    """`runtime(role)` (CR-DOC3-reviewer_challenger-01): the model behind an alias, no secrets."""

    role: RoleAlias
    location: Location
    provider: str
    family: str | None
    model_id: str
    version: str | None


class ToolCallResult(OpenModel):
    id: str
    name: str
    arguments_json: str
    arguments: dict[str, Any] | None
    extra_content: dict[str, Any] | None = None
    """Provider data to echo on this call in the next turn (Gemini 3 `thought_signature`)."""


class ChatResult(OpenModel):
    """One `chat()` outcome. Token, latency and cost figures add up every model call it made."""

    role: RoleAlias
    provider: str
    model_id: str
    location: Location
    text: str | None
    """`content` of the last call; reasoning text is never included."""
    parsed: Any | None
    """The JSON value, validated against the full response schema; None without a schema."""
    tool_calls: list[ToolCallResult]
    finish_reason: str | None
    tokens_in: int
    tokens_out: int
    latency_ms: int
    cost_estimate: Decimal | None
    call_ids: list[str]
    """One `llm.call` event per id (two-step and repairs make several)."""
    two_step: bool
    repairs: int


# --- what the gateway needs from the run context (RunContext L-10 satisfies it) ----------------


class RequestIds(Protocol):
    @property
    def request_id(self) -> str: ...
    @property
    def correlation_id(self) -> str: ...
    @property
    def project_id(self) -> str: ...


class EventEmitter(Protocol):
    def emit(self, kind: str, payload: Any, /) -> None: ...


class BlobWriter(Protocol):
    def put(self, data: bytes, *, data_class: DataClass) -> TraceBlobRef: ...


class LlmCallContext(Protocol):
    """The RunContext fields a model call reads. A6's RunContext provides them."""

    @property
    def run_id(self) -> str: ...
    @property
    def specialist_id(self) -> str: ...
    @property
    def request(self) -> RequestIds: ...
    @property
    def scope_ids(self) -> frozenset[str]: ...
    @property
    def events(self) -> EventEmitter: ...
    @property
    def blobs(self) -> BlobWriter: ...


@dataclass
class _Totals:
    call_ids: list[str] = field(default_factory=list[str])
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: int = 0
    costs: list[Decimal | None] = field(default_factory=list[Decimal | None])

    def cost(self) -> Decimal | None:
        known = [c for c in self.costs if c is not None]
        return sum(known, Decimal(0)) if known else None


@dataclass(frozen=True)
class _Schema:
    full: dict[str, Any]
    name: str
    model: type[BaseModel] | None


def _schema(response_schema: type[BaseModel] | Mapping[str, Any]) -> _Schema:
    if isinstance(response_schema, type):
        model = response_schema
        return _Schema(model.model_json_schema(), model.__name__, model)
    full = dict(response_schema)
    return _Schema(full, str(full.get("title") or "response"), None)


def _confidence_paths(schema: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if isinstance(schema, dict):
        node = cast(dict[str, Any], schema)
        for name, child in cast(dict[str, Any], node.get("properties") or {}).items():
            if name.lower() in _CONFIDENCE_KEYS:
                found.append(f"{path}.{name}")
            found.extend(_confidence_paths(child, f"{path}.{name}"))
        for key, child in node.items():
            if key != "properties":
                found.extend(_confidence_paths(child, f"{path}.{key}"))
    elif isinstance(schema, list):
        for i, child in enumerate(cast(list[Any], schema)):
            found.extend(_confidence_paths(child, f"{path}[{i}]"))
    return found


def _has_images(messages: Sequence[Mapping[str, Any]]) -> bool:
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, list):
            for part in cast(list[Any], content):
                if isinstance(part, Mapping) and cast(Mapping[str, Any], part).get("type") in {
                    "image_url",
                    "input_image",
                }:
                    return True
    return False


def _sanitize_messages_for_blob(messages: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Strip inline base64 data URIs before storing trace prompt blobs."""
    out: list[dict[str, Any]] = []
    for msg in messages:
        copy_msg = dict(msg)
        content = copy_msg.get("content")
        if isinstance(content, list):
            parts: list[Any] = []
            for part in cast(list[Any], content):
                if isinstance(part, Mapping):
                    p = dict(cast(Mapping[str, Any], part))
                    img = p.get("image_url")
                    if isinstance(img, Mapping):
                        url = str(cast(Mapping[str, Any], img).get("url") or "")
                        if url.startswith("data:"):
                            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
                            p["image_url"] = {"url": f"<data-uri:sha256:{digest}:len={len(url)}>"}
                    parts.append(p)
                else:
                    parts.append(part)
            copy_msg["content"] = parts
        out.append(copy_msg)
    return out


class LLMGateway:
    def __init__(
        self,
        models: ModelsFile,
        profile_id: str,
        *,
        get_http_client: GetHttpClient | None = None,
        call_context: CallContextFn = call_context,
        health: Callable[[ModelEntry], bool] | None = None,
        environ: Mapping[str, str] | None = None,
        clock: Callable[[], float] = time.monotonic,
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
        repair_budget: int = 1,
        on_use: Callable[[str, ModelEntry], None] | None = None,
        retries: int = 0,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """`retries`: how often a CLOUD alias's call is repeated on the SAME alias after a
        retryable failure (5xx, connection, or a 429 unless `Retry-After` exceeds `RETRY_CAP_S`);
        0 (the default) reports the first failure. Each attempt is its own `llm.call` event."""
        if retries < 0:
            raise ValueError(f"retries must be >= 0, got {retries}")
        if profile_id not in models.profiles:
            raise KeyError(f"profile {profile_id!r} is not in config/models.yaml")
        factory = get_http_client or stub_http_client_factory()
        self._models = models
        self.profile_id = profile_id
        self._entries: Mapping[RoleAlias, ModelEntry] = models.profiles[profile_id]
        primary_hosts = frozenset(
            host
            for entry in self._entries.values()
            if entry.api_key_env == "AMBER_PRIMARY_API_KEY"
            and (host := urlsplit(entry.base_url).hostname)
        )
        self._adapter = OpenAICompatAdapter(factory, environ=environ, primary_hosts=primary_hosts)
        self._search = GeminiSearchClient(factory, environ=environ, primary_hosts=primary_hosts)
        self._checker = CheckerClient(factory)
        self._environ = environ if environ is not None else os.environ
        self._call_context = call_context
        self._health = health
        self._on_use = on_use
        """Told `(run_id, entry)` after every call a model answered."""
        self._clock = clock
        self._new_id = new_id
        self._repair_budget = repair_budget
        self._retries = retries
        self._sleep = sleep
        self._costs = CostTable(models.costs)
        self.reviewer_same_family = self._reviewer_same_family()

    # --- resolution -----------------------------------------------------------------------------

    def _entry(self, role: RoleAlias | str) -> ModelEntry:
        alias = RoleAlias(role)
        entry = self._entries.get(alias)
        if entry is None:
            raise ModelUnavailable(
                f"{alias}: no model for this alias in profile {self.profile_id}", role=alias
            )
        return entry

    def _usable(self, role: RoleAlias | str) -> ModelEntry:
        entry = self._entry(role)
        if entry.placeholder:
            raise ModelUnavailable(
                f"{entry.alias}: placeholder entry ({entry.basis}); not signed, never called",
                role=entry.alias,
            )
        if entry.location == "LOCAL" and self._health is not None and not self._health(entry):
            raise ModelUnavailable(
                f"{entry.alias}: local model {entry.model_id} is down",
                role=entry.alias,
                retryable=True,
            )
        return entry

    def runtime(self, role: RoleAlias | str) -> ResolvedModel:
        entry = self._entry(role)
        return ResolvedModel(
            role=entry.alias,
            location=entry.location,
            provider=entry.provider,
            family=entry.family,
            model_id=entry.model_id,
            version=entry.server_version,
        )

    def _reviewer_same_family(self) -> bool:
        strong = self._entries.get(RoleAlias.STRONG)
        reviewer = self._entries.get(RoleAlias.REVIEWER)
        if strong is None or reviewer is None:
            return False
        if strong.location != "CLOUD" or reviewer.location != "CLOUD":
            return False
        if strong.provider != reviewer.provider:
            return False
        if strong.family is None or reviewer.family is None:
            return True  # unknown family on the same provider: conservative
        return strong.family == reviewer.family

    def checks_run(self) -> list[CheckRun]:
        if not self.reviewer_same_family:
            return []
        return [
            CheckRun(
                check_id=REVIEWER_SAME_FAMILY_CHECK_ID,
                result="fail",
                location=f"config/models.yaml profiles.{self.profile_id}.reviewer",
                message="warning: reviewer resolves to the same provider and family as strong",
            )
        ]

    # --- chat -----------------------------------------------------------------------------------

    async def chat(
        self,
        role: RoleAlias | str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        response_schema: type[BaseModel] | Mapping[str, Any] | None = None,
        *,
        ctx: LlmCallContext,
        purpose: str = "llm.chat",
        prompt_version: str = "unversioned",
        two_step: bool | None = None,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        data_class: DataClass = DataClass.INTERNAL,
        field_paths: Sequence[str] = (),
        on_delta: Callable[[StreamChunk], Awaitable[None] | None] | None = None,
    ) -> ChatResult:
        if RoleAlias(role) is RoleAlias.CHECKER:
            raise ValueError("the checker alias is not a chat model; use check()")
        schema = _schema(response_schema) if response_schema is not None else None
        if schema is not None:
            asked = _confidence_paths(schema.full)
            if asked:
                raise SchemaInvalid(
                    f"response schema asks the model for confidence at {asked}; "
                    "confidence is computed in code, never read from model text",
                    role=role,
                )
        entry = self._usable(role)
        caps = self._models.capabilities[entry.provider]
        if tools and not caps.tools:
            raise ModelUnavailable(
                f"{entry.alias}: {entry.provider} has no native tool calls", role=entry.alias
            )
        if _has_images(messages) and not caps.vision:
            raise ModelUnavailable(
                f"{entry.alias}: {entry.provider} has no vision capability", role=entry.alias
            )

        totals = _Totals()

        async def call(
            convo: Sequence[Mapping[str, Any]],
            *,
            with_tools: bool,
            response_format: Mapping[str, Any] | None = None,
            extra_body: Mapping[str, Any] | None = None,
            stream_cb: Callable[[StreamChunk], Awaitable[None] | None] | None = None,
        ) -> Completion:
            return await self._call(
                entry,
                convo,
                ctx=ctx,
                totals=totals,
                purpose=purpose,
                prompt_version=prompt_version,
                tools=tools if with_tools else None,
                response_format=response_format,
                extra_body=extra_body,
                max_output_tokens=max_output_tokens,
                temperature=temperature,
                data_class=data_class,
                field_paths=field_paths,
                response_model=schema.name if schema else None,
                on_delta=stream_cb,
            )

        if schema is None:
            done = await call(messages, with_tools=True, stream_cb=on_delta)
            return self._result(entry, done, totals, parsed=None, two_step=False, repairs=0)

        use_two_step = two_step if two_step is not None else entry.location == "LOCAL"
        wire_schema = to_local_safe(schema.full) if entry.location == "LOCAL" else schema.full
        response_format = (
            json_schema_format(schema.name, wire_schema)
            if caps.json_schema
            else {"type": "json_object"}
        )
        extra_body = FORMAT_EXTRA_BODY_LOCAL if entry.provider == "llamacpp" else None
        if use_two_step:
            notes = await call(messages, with_tools=False)
            convo: list[Mapping[str, Any]] = [*format_messages(notes.text or "", wire_schema)]
        else:
            convo = list(messages)
            extra_body = None
            if not caps.json_schema:
                # `json_object` carries no shape, so the endpoint has to be told in words.
                convo.append(schema_instruction(wire_schema))

        repairs = 0
        while True:
            done = await call(
                convo,
                with_tools=not use_two_step,
                response_format=response_format,
                extra_body=extra_body,
            )
            reply = done.text if caps.json_schema else unfenced(done.text)
            parsed, errors = self._validate(reply, schema)
            if not errors:
                return self._result(
                    entry, done, totals, parsed=parsed, two_step=use_two_step, repairs=repairs
                )
            if repairs >= self._repair_budget:
                raise SchemaInvalid(
                    f"{entry.alias}: output failed the response schema after {repairs} repair(s): "
                    + "; ".join(errors[:5]),
                    role=entry.alias,
                )
            repairs += 1
            convo = [*repair_messages(convo, done.text, errors)]

    @staticmethod
    def _validate(text: str | None, schema: _Schema) -> tuple[Any, list[str]]:
        if text is None:
            return None, ["$: no content in the reply"]
        try:
            value = json.loads(text)
        except ValueError as exc:
            return None, [f"$: not valid JSON ({exc})"]
        errors = post_validate(value, schema.full)
        if not errors and schema.model is not None:
            try:
                schema.model.model_validate(value)
            except ValidationError as exc:
                errors = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        return (value, []) if not errors else (None, errors)

    def _result(
        self,
        entry: ModelEntry,
        done: Completion,
        totals: _Totals,
        *,
        parsed: Any,
        two_step: bool,
        repairs: int,
    ) -> ChatResult:
        return ChatResult(
            role=entry.alias,
            provider=entry.provider,
            model_id=done.model_id,
            location=entry.location,
            text=done.text,
            parsed=parsed,
            tool_calls=[
                ToolCallResult(
                    id=c.id,
                    name=c.name,
                    arguments_json=c.arguments_json,
                    arguments=c.arguments,
                    extra_content=c.extra_content,
                )
                for c in done.tool_calls
            ],
            finish_reason=done.finish_reason,
            tokens_in=totals.tokens_in,
            tokens_out=totals.tokens_out,
            latency_ms=totals.latency_ms,
            cost_estimate=totals.cost(),
            call_ids=list(totals.call_ids),
            two_step=two_step,
            repairs=repairs,
        )

    def _ambient(
        self,
        entry: ModelEntry,
        ctx: LlmCallContext,
        *,
        purpose: str,
        field_paths: Sequence[str],
        max_output_tokens: int | None = None,
    ) -> Any:
        request = ctx.request
        return self._call_context(
            run_id=ctx.run_id,
            request_id=request.request_id,
            correlation_id=request.correlation_id,
            project_id=request.project_id,
            scope_id=min(ctx.scope_ids) if ctx.scope_ids else request.project_id,
            caller=ctx.specialist_id,
            channel=_CHANNEL,
            call_kind=_CALL_KIND,
            purpose=purpose,
            field_paths=field_paths,
            model_id=entry.model_id,
            role_alias=entry.alias.value,
            max_output_tokens=max_output_tokens,
        )

    def _retry_delay(self, exc: ModelUnavailable, entry: ModelEntry, attempt: int) -> float | None:
        """Seconds to wait before retry number `attempt + 1`, or None to report `exc`."""
        if attempt >= self._retries or entry.location != "CLOUD" or not exc.retryable:
            return None
        if isinstance(exc, QuotaExceeded):
            hint = exc.retry_after_s
            if hint is None:
                return min(RETRY_CAP_S, 15.0 * (attempt + 1))
            return hint if hint <= RETRY_CAP_S else None
        return min(RETRY_CAP_S, RETRY_BASE_S * 2**attempt)

    async def _call(
        self, entry: ModelEntry, messages: Sequence[Mapping[str, Any]], **kwargs: Any
    ) -> Completion:
        """One model call, repeated on the same alias after a retryable failure (`retries`)."""
        attempt = 0
        while True:
            try:
                return await self._attempt(entry, messages, **kwargs)
            except ModelUnavailable as exc:
                delay = self._retry_delay(exc, entry, attempt)
                if delay is None:
                    raise
                attempt += 1
                _LOG.warning(
                    "llm retry %d/%d in %.1f s: %s", attempt, self._retries, delay, exc.message
                )
                await self._sleep(delay)

    async def _attempt(
        self,
        entry: ModelEntry,
        messages: Sequence[Mapping[str, Any]],
        *,
        ctx: LlmCallContext,
        totals: _Totals,
        purpose: str,
        prompt_version: str,
        tools: Sequence[Mapping[str, Any]] | None,
        response_format: Mapping[str, Any] | None,
        extra_body: Mapping[str, Any] | None,
        max_output_tokens: int | None,
        temperature: float | None,
        data_class: DataClass,
        field_paths: Sequence[str],
        response_model: str | None,
        on_delta: Callable[[StreamChunk], Awaitable[None] | None] | None = None,
    ) -> Completion:
        call_id = self._new_id()
        totals.call_ids.append(call_id)
        ctx.events.emit("llm.started", LlmStartedPayload(call_id=call_id, role=entry.alias))
        prompt: dict[str, Any] = {
            "model": entry.model_id,
            "messages": _sanitize_messages_for_blob(messages),
        }
        if tools:
            prompt["tools"] = list(tools)
        if response_format is not None:
            prompt["response_format"] = dict(response_format)
        prompt_ref = ctx.blobs.put(
            json.dumps(prompt, sort_keys=True, ensure_ascii=False).encode(), data_class=data_class
        ).ref
        started = self._clock()

        def record(done: Completion | None, error_type: str | None) -> None:
            latency = round((self._clock() - started) * 1000)
            tokens_in = done.tokens_in if done else 0
            tokens_out = done.tokens_out if done else 0
            cost = self._costs.estimate(entry.model_id, tokens_in, tokens_out) if done else None
            completion_ref = None
            if done is not None:
                body = (
                    done.text.encode()
                    if done.text is not None
                    else json.dumps([c.__dict__ for c in done.tool_calls], sort_keys=True).encode()
                )
                completion_ref = ctx.blobs.put(body, data_class=data_class).ref
            totals.tokens_in += tokens_in
            totals.tokens_out += tokens_out
            totals.latency_ms += latency
            totals.costs.append(cost)
            ctx.events.emit(
                "llm.call",
                LlmCallPayload(
                    call_id=call_id,
                    role=entry.alias,
                    provider=entry.provider,
                    model_id=done.model_id if done else entry.model_id,
                    location=entry.location,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    latency_ms=latency,
                    cost_estimate=cost,
                    prompt_ref=prompt_ref,
                    completion_ref=completion_ref,
                    finish_reason=done.finish_reason if done else None,
                    time_to_first_chunk_ms=done.time_to_first_chunk_ms if done else None,
                    prompt_version=prompt_version,
                    response_model=response_model,
                    error_type=error_type,
                ),
            )

        try:
            with self._ambient(
                entry,
                ctx,
                purpose=purpose,
                field_paths=field_paths,
                max_output_tokens=max_output_tokens,
            ):
                if on_delta is None:
                    done = await self._adapter.complete(
                        entry,
                        messages=messages,
                        caller=ctx.specialist_id,
                        purpose=purpose,
                        tools=tools,
                        response_format=response_format,
                        extra_body=extra_body,
                        max_tokens=max_output_tokens,
                        temperature=temperature,
                    )
                else:
                    final: Completion | None = None
                    async for item in self._adapter.stream_complete(
                        entry,
                        messages=messages,
                        caller=ctx.specialist_id,
                        purpose=purpose,
                        tools=tools,
                        response_format=response_format,
                        extra_body=extra_body,
                        max_tokens=max_output_tokens,
                        temperature=temperature,
                    ):
                        if isinstance(item, StreamChunk):
                            res = on_delta(item)
                            if inspect.isawaitable(res):
                                await res
                        else:
                            final = item
                    if final is None:
                        raise ModelUnavailable(
                            f"{entry.alias}: stream finished without a completion", role=entry.alias
                        )
                    done = final
        except Exception as exc:
            record(None, exc.code.value if isinstance(exc, LlmError) else type(exc).__name__)
            raise
        self._used(ctx, entry)
        record(done, None)
        return done

    # --- search & url grounding (Gemini Google Search / url_context) --------------------------

    async def search_web(
        self,
        role: RoleAlias | str,
        query: str,
        *,
        ctx: LlmCallContext,
        max_results: int = 5,
        purpose: str = "llm.chat",
    ) -> WebSearchOutcome:
        """Run Gemini native `google_search` grounding through the allowlisted Gemini endpoint."""
        entry = self._usable(role)
        attempt = 0
        while True:
            try:
                with self._ambient(entry, ctx, purpose=purpose, field_paths=()):
                    outcome = await self._search.search(
                        entry,
                        query,
                        environ=self._environ,
                        caller=ctx.specialist_id,
                        purpose=purpose,
                        max_results=max_results,
                    )
                self._used(ctx, entry)
                return outcome
            except QuotaExceeded as exc:
                return WebSearchOutcome(
                    query=query,
                    summary="",
                    queries=(),
                    sources=(),
                    provider=entry.provider,
                    model_id=entry.model_id,
                    quota_exceeded=True,
                    error=exc.message,
                )
            except ModelUnavailable as exc:
                delay = self._retry_delay(exc, entry, attempt)
                if delay is None:
                    raise
                attempt += 1
                await self._sleep(delay)

    @property
    def can_search_leads(self) -> bool:
        return bool(self._environ.get("TINYFISH_API_KEY"))

    async def search_leads(
        self, query: str, *, ctx: LlmCallContext, max_results: int = 5
    ) -> WebSearchOutcome:
        """Search the web for a query that code wrote. Never pass a model's words or document
        text here: the query leaves for a third-party service."""
        entry = self._usable(RoleAlias.MID)
        with self._ambient(entry, ctx, purpose="llm.chat", field_paths=()):
            return await self._search.search_tinyfish(
                query,
                self._environ["TINYFISH_API_KEY"],
                caller=ctx.specialist_id,
                max_results=max_results,
            )

    async def read_urls(
        self,
        role: RoleAlias | str,
        urls: Sequence[str],
        prompt: str,
        *,
        ctx: LlmCallContext,
        purpose: str = "llm.chat",
        source_only: bool = False,
    ) -> WebSearchOutcome:
        """Inspect URLs via Gemini native `url_context` tool."""
        entry = self._usable(role)
        with self._ambient(entry, ctx, purpose=purpose, field_paths=()):
            outcome = await self._search.read_urls(
                entry,
                urls,
                prompt,
                environ=self._environ,
                caller=ctx.specialist_id,
                purpose=purpose,
                source_only=source_only,
            )
        if not source_only:
            self._used(ctx, entry)
        return outcome

    # --- check (CR-DOC3-reviewer_challenger-01) -------------------------------------------------

    async def check(self, claim: str, evidence_text: str, *, ctx: LlmCallContext) -> CheckOutcome:
        """Grounded-claim check on the `checker` service; never inline V5 for specialists (§3.4)."""
        entry = self._usable(RoleAlias.CHECKER)
        with self._ambient(entry, ctx, purpose="checker.check", field_paths=()):
            outcome = await self._checker.check(
                entry, claim, evidence_text, caller=ctx.specialist_id
            )
        self._used(ctx, entry)
        return outcome

    def _used(self, ctx: LlmCallContext, entry: ModelEntry) -> None:
        if self._on_use is not None:
            self._on_use(ctx.run_id, entry)
