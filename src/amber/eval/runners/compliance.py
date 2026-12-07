"""Eval runner for `spec_submittal_compliance` (DOC4 B8, SP7)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, cast

import yaml
from pydantic import BaseModel

from amber.core.contract.registries import DataClass, RoleAlias
from amber.core.llm.gateway import ChatResult, LlmCallContext, ToolCallResult
from amber.core.wiring import CONFIG_ROOT
from amber.eval.ablations import AblationUnsupported, RunConfig
from amber.eval.harness import RunOutput, register_runner
from amber.eval.results import LatencySample
from amber.eval.runners._offline import OfflineEvalGateway, build_case_context
from amber.generator.case import Case
from amber.specialists.compliance import ComplianceSpecialist

__all__ = ["run_compliance"]

_NUM_UNIT_RE = re.compile(
    r"(?:(>=|<=|>|<|=|at least|not exceed|minimum|maximum)\s*)?"
    r"(-?\d+(?:\.\d+)?)\s*([A-Za-z%/°][A-Za-z0-9/%°-]*)?",
    re.IGNORECASE,
)


def _load_dict_terms() -> list[tuple[str, list[str], str | None]]:
    raw = yaml.safe_load((CONFIG_ROOT / "compliance" / "dictionary.yaml").read_text("utf-8"))
    out: list[tuple[str, list[str], str | None]] = []
    for e in cast("list[dict[str, Any]]", raw["entries"]):
        out.append((str(e["parameter"]), [str(s) for s in e["synonyms"]], e.get("canonical_unit")))
    return out


class _ComplianceOfflineGateway(OfflineEvalGateway):
    """Drives real `AgentLoop` tool calls & Pass-2 claims from document text only (no key peek)."""

    def __init__(self, models: Any, profile: str) -> None:
        super().__init__(models, profile)
        self._terms = _load_dict_terms()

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
        on_delta: Any = None,
    ) -> ChatResult:
        del (
            purpose,
            prompt_version,
            two_step,
            max_output_tokens,
            temperature,
            data_class,
            field_paths,
            on_delta,
        )
        entry = self._entry(role)
        if response_schema is not None:
            return self._pass2_claims(entry, messages)
        return self._pass1_tools(entry, messages, tools or ())

    def _pass1_tools(
        self,
        entry: Any,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
    ) -> ChatResult:
        tool_names = {
            str(cast("dict[str, Any]", t.get("function") or {}).get("name") or "") for t in tools
        }
        is_build = "outline_spec" in tool_names
        want_side = "requirement" if is_build else "claim"

        called_names: list[str] = []
        listed_docs: list[dict[str, Any]] = []
        read_pages: dict[str, str] = {}
        cited_quotes: set[tuple[str, str]] = set()
        for msg in messages:
            if msg.get("role") == "assistant":
                for tc in cast("list[dict[str, Any]]", msg.get("tool_calls") or []):
                    fn = cast("dict[str, Any]", tc.get("function") or {})
                    nm = str(fn.get("name") or "")
                    called_names.append(nm)
                    if nm == "cite":
                        try:
                            args = json.loads(str(fn.get("arguments") or "{}"))
                            cited_quotes.add(
                                (str(args.get("document_id") or ""), str(args.get("quote") or ""))
                            )
                        except ValueError:
                            pass
            elif msg.get("role") == "tool":
                try:
                    data = json.loads(str(msg.get("content") or "{}"))
                except ValueError:
                    continue
                if "documents" in data and isinstance(data["documents"], list):
                    listed_docs = cast("list[dict[str, Any]]", data["documents"])
                elif "document_id" in data and "text" in data:
                    read_pages[str(data["document_id"])] = str(data["text"])

        calls: list[ToolCallResult] = []
        if "list_documents" not in called_names:
            calls.append(
                ToolCallResult(
                    id="eval_list",
                    name="list_documents",
                    arguments_json="{}",
                    arguments={},
                )
            )
        else:
            target_ids = [
                str(d["document_id"])
                for d in listed_docs
                if str(d.get("doc_type") or "") == want_side
            ]
            unread = [did for did in target_ids if did not in read_pages]
            if unread:
                for idx, did in enumerate(unread):
                    args = {"document_id": did, "page": 1}
                    calls.append(
                        ToolCallResult(
                            id=f"eval_rp_{idx}",
                            name="read_page",
                            arguments_json=json.dumps(args),
                            arguments=args,
                        )
                    )
            else:
                for did in target_ids:
                    text = read_pages.get(did, "")
                    for raw_ln in text.splitlines():
                        line = raw_ln.strip()
                        if not line:
                            continue
                        low = line.casefold()
                        matched_param: str | None = None
                        matched_term = ""
                        for param, syns, _canon in self._terms:
                            for syn in syns:
                                if syn.casefold() in low:
                                    matched_param = param
                                    matched_term = syn
                                    break
                            if matched_param is not None:
                                break
                        if matched_param is None:
                            continue
                        if _NUM_UNIT_RE.search(line[low.find(matched_term.casefold()) :]) is None:
                            continue
                        if (did, line) in cited_quotes:
                            continue
                        pos = text.find(line)
                        loc = (
                            {"page": 1, "bbox": None, "char_span": [pos, pos + len(line)]}
                            if pos >= 0
                            else {"page": 1, "bbox": None}
                        )
                        prefix = "requirement" if is_build else "claim"
                        args = {
                            "document_id": did,
                            "locator": loc,
                            "quote": line,
                            "claim_supported": f"{prefix}:{matched_param}",
                        }
                        calls.append(
                            ToolCallResult(
                                id=f"eval_cite_{len(calls)}",
                                name="cite",
                                arguments_json=json.dumps(args),
                                arguments=args,
                            )
                        )
        return ChatResult(
            role=entry.alias,
            provider=entry.provider,
            model_id=entry.model_id,
            location=entry.location,
            text=None if calls else "Collected evidence.",
            parsed=None,
            tool_calls=calls,
            finish_reason="tool_calls" if calls else "stop",
            tokens_in=0,
            tokens_out=0,
            latency_ms=0,
            cost_estimate=Decimal(0),
            call_ids=[],
            two_step=(entry.location == "LOCAL"),
            repairs=0,
        )

    def _pass2_claims(self, entry: Any, messages: Sequence[Mapping[str, Any]]) -> ChatResult:
        claims: list[dict[str, Any]] = []
        last_content = str(messages[-1].get("content") or "{}") if messages else "{}"
        try:
            brief = cast("dict[str, Any]", json.loads(last_content))
        except ValueError:
            brief = {}
        ev_list = cast("list[dict[str, Any]]", brief.get("evidence") or [])
        for idx, ev in enumerate(ev_list):
            ev_id = str(ev.get("evidence_id") or "")
            quote = str(ev.get("quote") or "")
            supported = str(ev.get("claim_supported") or "")
            param = supported.split(":", 1)[1] if ":" in supported else "rated_output_power"
            m = _NUM_UNIT_RE.search(quote)
            num = m.group(2) if m else quote
            unit = (m.group(3) if m else None) or "kW"
            claims.append(
                {
                    "claim_id": f"c_{idx}",
                    "statement": f"{param} stated as {num} {unit}.",
                    "field": param,
                    "value": num,
                    "unit": unit,
                    "kind": "extraction",
                    "evidence_ids": [ev_id],
                }
            )
        parsed = {"claims": claims}
        return ChatResult(
            role=entry.alias,
            provider=entry.provider,
            model_id=entry.model_id,
            location=entry.location,
            text=json.dumps(parsed),
            parsed=parsed,
            tool_calls=[],
            finish_reason="stop",
            tokens_in=0,
            tokens_out=0,
            latency_ms=0,
            cost_estimate=Decimal(0),
            call_ids=[],
            two_step=(entry.location == "LOCAL"),
            repairs=0,
        )


def _doc_types(task: dict[str, Any], case: Case) -> dict[str, str]:
    types: dict[str, str] = {}
    for did in cast("list[str]", task.get("spec_document_ids") or []):
        types[str(did)] = "requirement"
    for did in cast("list[str]", task.get("addendum_document_ids") or []):
        types[str(did)] = "requirement"
    for did in cast("list[str]", task.get("drawing_document_ids") or []):
        types[str(did)] = "requirement"
    for did in cast("list[str]", task.get("submittal_document_ids") or []):
        types[str(did)] = "claim"
    for did in cast("list[str]", task.get("candidate_document_ids") or []):
        types[str(did)] = "claim"
    for d in case.documents:
        types.setdefault(d.document_id, "requirement")
    return types


async def run_compliance(case: Case, config: RunConfig, repeat: int) -> RunOutput:
    """Execute real `ComplianceSpecialist` on `case` in pipeline or agentic mode."""
    if config.flags.get("trigger_mode") == "review_everything":
        raise AblationUnsupported("compliance eval runner does not override trigger_mode")
    task = dict(cast("dict[str, Any]", case.request.get("task") or {}))
    size = (
        "medium"
        if case.tool in ("compliance.check_submittal", "compliance.build_requirement_set")
        else "small"
    )
    specialist = ComplianceSpecialist()
    async with build_case_context(
        case,
        config,
        repeat,
        specialist_folder="compliance",
        doc_types=_doc_types(task, case),
        roles=("submittal_reviewer",),
        price_view=False,
        size=size,
        max_parallel_units=2,
        llm_factory=_ComplianceOfflineGateway,
    ) as ctx:
        env = await specialist.run(case.tool, ctx.request, ctx)
        return RunOutput(
            envelope=env,
            latency=LatencySample(per_llm_call_ms=[], specialist_run_ms=env.run.duration_ms),
        )


register_runner("spec_submittal_compliance", run_compliance)
