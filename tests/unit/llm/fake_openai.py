"""A fake OpenAI-compatible server for the core/llm adapter contract test (DOC3-overall §3.7).

It is an `httpx.MockTransport` handler, so no socket is opened (tests/conftest.py blocks them).
It checks every request against the OpenAI chat-completions wire shape that cloud providers and
llama-server accept, records it, and answers from a queue of scripted replies.
"""

from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass, field
from typing import Any, cast

import httpx

__all__ = ["FakeOpenAIServer", "Reply"]

_ROLES = {"system", "user", "assistant", "tool", "developer"}
_REQUEST_KEYS = {
    "model",
    "messages",
    "tools",
    "tool_choice",
    "response_format",
    "max_tokens",
    "max_completion_tokens",
    "temperature",
    "chat_template_kwargs",
    "seed",
}


@dataclass(frozen=True)
class Reply:
    """One scripted answer: text content, tool calls, or an HTTP error status."""

    content: str | None = None
    tool_calls: tuple[tuple[str, str, str], ...] = ()
    """(id, name, arguments_json) per call."""
    tool_call_extra: tuple[dict[str, Any] | None, ...] = ()
    """Optional `extra_content` dict per tool call (e.g. Gemini `thought_signature`)."""
    reasoning_content: str | None = None
    finish_reason: str = "stop"
    prompt_tokens: int = 11
    completion_tokens: int = 7
    status: int = 200
    headers: tuple[tuple[str, str], ...] = ()
    """Extra response headers, sent with an error status (e.g. `Retry-After` on a 429)."""


class ContractViolation(AssertionError):
    """The adapter sent something an OpenAI-compatible server would not accept."""


def _check_request(request: httpx.Request, body: dict[str, Any]) -> None:
    if request.method != "POST" or not request.url.path.endswith("/chat/completions"):
        raise ContractViolation(f"unexpected endpoint {request.method} {request.url.path}")
    if request.headers.get("content-type") != "application/json":
        raise ContractViolation("body must be JSON")
    if not request.headers.get("authorization", "").startswith("Bearer "):
        raise ContractViolation("missing bearer authorization header")
    unknown = set(body) - _REQUEST_KEYS
    if unknown:
        raise ContractViolation(f"unknown request keys {sorted(unknown)}")
    if not isinstance(body.get("model"), str) or not body["model"]:
        raise ContractViolation("model must be a non-empty string")
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ContractViolation("messages must be a non-empty list")
    for message in cast(list[Any], messages):
        if not isinstance(message, dict) or cast(dict[str, Any], message).get("role") not in _ROLES:
            raise ContractViolation(f"bad message {message!r}")
    fmt = body.get("response_format")
    if fmt is not None:
        fmt = cast(dict[str, Any], fmt)
        if fmt.get("type") == "json_schema":
            inner = cast(dict[str, Any], fmt.get("json_schema", {}))
            if not isinstance(inner.get("name"), str) or not isinstance(inner.get("schema"), dict):
                raise ContractViolation("json_schema response_format needs name and schema")
        elif fmt.get("type") not in {"json_object", "text"}:
            raise ContractViolation(f"bad response_format {fmt!r}")
    for tool in cast(list[dict[str, Any]], body.get("tools") or []):
        function = cast(dict[str, Any], tool.get("function", {}))
        if tool.get("type") != "function" or not isinstance(function.get("name"), str):
            raise ContractViolation(f"bad tool {tool!r}")


@dataclass
class FakeOpenAIServer:
    """Scripted OpenAI-compatible endpoint. A host in `down_hosts` refuses like a dead server."""

    replies: deque[Reply] = field(default_factory=deque[Reply])
    requests: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    hosts: list[str] = field(default_factory=list[str])
    down_hosts: set[str] = field(default_factory=set[str])

    def script(self, *replies: Reply) -> FakeOpenAIServer:
        self.replies.extend(replies)
        return self

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        host = f"{request.url.host}:{request.url.port or 443}"
        self.hosts.append(host)
        if host in self.down_hosts:
            raise httpx.ConnectError("connection refused", request=request)
        body = cast(dict[str, Any], json.loads(request.content))
        _check_request(request, body)
        self.requests.append(body)
        reply = self.replies.popleft() if self.replies else Reply(content="ok")
        if reply.status != 200:
            return httpx.Response(
                reply.status,
                json={"error": {"message": "scripted error"}},
                headers=dict(reply.headers),
            )
        message: dict[str, Any] = {"role": "assistant", "content": reply.content}
        if reply.reasoning_content is not None:
            message["reasoning_content"] = reply.reasoning_content
        if reply.tool_calls:
            message["tool_calls"] = [
                {
                    "id": cid,
                    "type": "function",
                    "function": {"name": name, "arguments": args},
                    **(
                        {"extra_content": reply.tool_call_extra[idx]}
                        if idx < len(reply.tool_call_extra)
                        and reply.tool_call_extra[idx] is not None
                        else {}
                    ),
                }
                for idx, (cid, name, args) in enumerate(reply.tool_calls)
            ]
        return httpx.Response(
            200,
            json={
                "id": f"chatcmpl-{len(self.requests)}",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [{"index": 0, "finish_reason": reply.finish_reason, "message": message}],
                "usage": {
                    "prompt_tokens": reply.prompt_tokens,
                    "completion_tokens": reply.completion_tokens,
                    "total_tokens": reply.prompt_tokens + reply.completion_tokens,
                },
            },
        )
