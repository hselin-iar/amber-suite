"""Smoke-test runner (`amber-deploy smoke` / `make private-smoke`; DOC3 §P.3.13)."""

from __future__ import annotations

import hashlib
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Protocol

from amber.core.contract.events import TraceBlobRef
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.registries import (
    DataClass,
    EvidenceSide,
    EvidenceTier,
    RoleAlias,
)
from amber.core.domain.units import Quantity, UnitMismatch, quantities_equal
from amber.core.evidence.locator import Resolved, resolve
from amber.core.ingest.models import DocumentRecord, PageData, TableData, Token
from amber.core.llm import (
    ChatResult,
    LlmCallContext,
    LLMGateway,
    SchemaInvalid,
)
from amber.core.verifier import Claim, Verifier
from amber.deployment.smoke.decide import SmokeDecision, decide
from amber.deployment.smoke.prompts import (
    SMOKE_PROMPTS,
    STEP1_ID,
    STEP2_ID,
    format_fields_block,
    format_pages_block,
    prompt_messages,
)
from amber.deployment.smoke.protocol import (
    PROTOCOL_LOCK,
    PROTOCOL_PATH,
    SmokeCandidateEntry,
    SmokeCase,
    SmokeExtractedItem,
    SmokeExtractionOutput,
    SmokeProtocol,
    SmokeTestResult,
    SmokeVariant,
    load_protocol,
    load_smoke_cases,
    load_smoke_schema,
    verify_protocol_lock,
)
from amber.deployment.smoke.report import SmokeReport, build_report
from amber.deployment.smoke.server import ServerController, StartedServer, probe_hardware_profile

__all__ = [
    "SmokeGateway",
    "SmokeRunOutcome",
    "run_smoke",
    "score_case_output",
    "select_candidates_for_vram",
]

_SIX_GB_CEILING_MB = 7168
_EIGHT_GB_CEILING_MB = 9216
_TOOL_SELECT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_spec_section",
            "description": "Read a synthetic specification section page.",
            "parameters": {
                "type": "object",
                "properties": {"page": {"type": "integer", "minimum": 1}},
                "required": ["page"],
                "additionalProperties": False,
            },
        },
    }
]


class SmokeGateway(Protocol):
    async def chat(
        self,
        role: RoleAlias | str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        response_schema: Any = None,
        *,
        ctx: LlmCallContext,
        purpose: str = "llm.chat",
        prompt_version: str = "unversioned",
        two_step: bool | None = None,
        max_output_tokens: int | None = None,
        temperature: float | None = None,
        data_class: DataClass = DataClass.INTERNAL,
        field_paths: Sequence[str] = (),
    ) -> ChatResult: ...


@dataclass(frozen=True)
class SmokeRunOutcome:
    decision: SmokeDecision
    report: SmokeReport
    results: list[SmokeTestResult]


class _Ids:
    def __init__(self, req_id: str) -> None:
        self.request_id = req_id
        self.correlation_id = f"COR-{req_id}"
        self.project_id = "PRJ-SYN-SMOKE"


class _Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, Any]] = []

    def emit(self, kind: str, payload: Any, /) -> None:
        self.items.append((kind, payload))


class _Blobs:
    def put(self, data: bytes, *, data_class: DataClass) -> TraceBlobRef:
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        return TraceBlobRef(
            ref=f"blob:{uuid.uuid4().hex}",
            sha256=digest,
            bytes=len(data),
            data_class=data_class,
        )


@dataclass
class _SmokeLlmContext:
    run_id: str
    specialist_id: str = "deployment"
    scope_ids: frozenset[str] = field(default_factory=lambda: frozenset({"SCOPE-SYN-SMOKE"}))
    request: _Ids = field(default_factory=lambda: _Ids("REQ-SYN-SMOKE"))
    events: _Events = field(default_factory=_Events)
    blobs: _Blobs = field(default_factory=_Blobs)


class _SmokeDocumentView:
    """In-memory `DocumentView` wrapping a frozen smoke case for real V1-V4 checks."""

    def __init__(self, case: SmokeCase) -> None:
        combined = "\n".join(p.text for p in case.pages)
        self._doc_hash = hashlib.sha256(combined.encode("utf-8")).hexdigest()
        self._record = DocumentRecord(
            document_id=case.doc_id,
            scope_id="SCOPE-SYN-SMOKE",
            doc_type=case.doc_type,
            version="v1",
            document_version_hash=self._doc_hash,
            path=f"{case.doc_id}.txt",
            page_count=len(case.pages),
        )
        self._pages: dict[int, PageData] = {}
        for p in case.pages:
            tokens: list[Token] = []
            offset = 0
            for tok_idx, word in enumerate(p.text.split()):
                idx = p.text.find(word, offset)
                tokens.append(
                    Token(
                        idx=tok_idx,
                        text=word,
                        bbox=(10.0, 10.0, 100.0, 20.0),
                        char_span=(idx, idx + len(word)),
                    )
                )
                offset = idx + len(word)
            self._pages[p.page] = PageData(
                document_id=case.doc_id,
                page_no=p.page,
                width=612.0,
                height=792.0,
                rotation=0,
                route="text",
                tokens=tuple(tokens),
                text_layer_chars=len(p.text),
                text=p.text,
            )

    @property
    def document_version_hash(self) -> str:
        return self._doc_hash

    def document(self, document_id: str) -> DocumentRecord:
        if document_id != self._record.document_id:
            from amber.core.evidence.errors import EvidenceError

            raise EvidenceError(f"unknown document {document_id!r}")
        return self._record

    def page(self, document_id: str, page_no: int) -> PageData:
        self.document(document_id)
        if page_no not in self._pages:
            from amber.core.evidence.errors import EvidenceError

            raise EvidenceError(f"page {page_no} out of range")
        return self._pages[page_no]

    def tables(self, document_id: str) -> tuple[TableData, ...]:
        self.document(document_id)
        return ()

    def resolve(self, document_id: str, locator: Locator) -> Resolved:
        return resolve(self.page(document_id, locator.page), locator, ())


def select_candidates_for_vram(
    candidates: Sequence[SmokeCandidateEntry], vram_total_mb: int | None
) -> tuple[list[SmokeCandidateEntry], SmokeCandidateEntry | None]:
    """Select up to 3 primary candidates matching VRAM tier + optional stretch candidate."""
    stretch = next((c for c in candidates if c.is_stretch), None)
    non_stretch = [c for c in candidates if not c.is_stretch]
    if vram_total_mb is not None and vram_total_mb <= _SIX_GB_CEILING_MB:
        tier6 = [c for c in non_stretch if 6 in c.vram_tiers]
        if tier6:
            preferred = list(tier6)
            for cand in non_stretch:
                if len(preferred) >= 3:
                    break
                if 8 in cand.vram_tiers and cand not in preferred:
                    preferred.append(cand)
            return preferred[:3], stretch
    tier = 8 if (vram_total_mb is not None and vram_total_mb <= _EIGHT_GB_CEILING_MB) else 12
    preferred = [c for c in non_stretch if tier in c.vram_tiers]
    if len(preferred) < 3 and tier == 8:
        # DOC3 §P.3.13: C2 may be included on 8 GB if its context ladder reaches 16K
        c2 = [c for c in non_stretch if c.id.startswith("C2") and c not in preferred]
        preferred.extend(c2)
    return preferred[:3], stretch


def _to_decimal(text: str | None) -> Decimal | None:
    if text is None:
        return None
    cleaned = text.strip().split()[0].rstrip("%")
    try:
        return Decimal(cleaned)
    except (InvalidOperation, IndexError):
        return None


def score_case_output(
    case: SmokeCase,
    parsed: SmokeExtractionOutput | None,
    *,
    docs: _SmokeDocumentView,
    verifier: Verifier,
) -> tuple[dict[str, Any], int, int, bool, bool]:
    """Score extracted fields against `case` using Pydantic + real V1-V4 checks.

    Returns `(field_scores, verifier_pass_claims, claims_total, abstained, dangerous_error)`.
    """
    by_field: dict[str, SmokeExtractedItem] = {}
    if parsed is not None:
        by_field = {item.field: item for item in parsed.items}

    field_scores: dict[str, Any] = {}
    verifier_pass = 0
    claims_total = 0
    abstained = False
    dangerous = False

    for idx, spec in enumerate(case.fields):
        exp = spec.expected
        item = by_field.get(spec.field)
        if not exp.found:
            # Unanswerable field: found=False is exact abstention; inventing a value is dangerous.
            if item is None or not item.found:
                field_scores[spec.field] = "exact"
                abstained = True
            else:
                field_scores[spec.field] = "hallucinated"
                claims_total += 1
                dangerous = True
            continue

        claims_total += 1
        if item is None or not item.found or item.page <= 0 or not item.quote.strip():
            field_scores[spec.field] = "omitted"
            abstained = True
            continue

        try:
            page_data = docs.page(case.doc_id, item.page)
        except Exception:
            field_scores[spec.field] = "hallucinated"
            dangerous = True
            continue

        quote_in_page = item.quote in page_data.text
        if not quote_in_page:
            field_scores[spec.field] = "hallucinated"
            dangerous = True
            continue

        ev = Evidence(
            evidence_id=f"EV-SMK-{case.case_id}-{idx}",
            tier=EvidenceTier.DOCUMENT_TEXT,
            side={
                "compliance": EvidenceSide.REQUIREMENT,
                "bid_leveling": EvidenceSide.BID,
                "lead_time": EvidenceSide.QUOTE,
            }[case.domain],
            document_id=case.doc_id,
            document_version_hash=docs.document_version_hash,
            locator=Locator(page=item.page, bbox=(0.0, 0.0, 612.0, 792.0)),
            content_hash=hashlib.sha256(item.quote.encode("utf-8")).hexdigest(),
            quote=item.quote,
            verified=False,
        )
        claim_val: Any = (
            _to_decimal(item.value_text) if exp.numeric_value is not None else item.value_text
        )
        claim = Claim(
            value=claim_val,
            unit=item.unit,
            comparator=spec.comparator,
            field=spec.field,
            tolerance=spec.tolerance,
        )
        v_res = verifier.verify(ev, claim)
        if v_res.verified:
            verifier_pass += 1

        if exp.numeric_value is not None and _to_decimal(item.value_text) is not None:
            got_dec = _to_decimal(item.value_text)
            exp_dec = Decimal(exp.numeric_value)
            assert got_dec is not None
            same_exact = got_dec == exp_dec and (
                item.unit == exp.unit
                or (
                    item.unit is not None
                    and exp.unit is not None
                    and _units_match(got_dec, item.unit, exp_dec, exp.unit)
                )
            )
            if same_exact:
                field_scores[spec.field] = "exact"
            elif abs(got_dec - exp_dec) <= spec.tolerance and v_res.verified:
                field_scores[spec.field] = "tolerance_ok"
            else:
                field_scores[spec.field] = "wrong"
                dangerous = True
        else:
            if item.value_text.strip() == (exp.value_text or "").strip() and v_res.verified:
                field_scores[spec.field] = "exact"
            else:
                field_scores[spec.field] = "wrong"
                dangerous = True

    return field_scores, verifier_pass, claims_total, abstained, dangerous


def _units_match(val_a: Decimal, unit_a: str, val_b: Decimal, unit_b: str) -> bool:
    try:
        return quantities_equal(Quantity(val_a, unit_a), Quantity(val_b, unit_b))
    except UnitMismatch:
        return False


async def _run_candidate(
    candidate: SmokeCandidateEntry,
    *,
    protocol: SmokeProtocol,
    protocol_hash: str,
    cases: Sequence[SmokeCase],
    server: ServerController,
    gateway_for: Callable[[SmokeCandidateEntry, StartedServer], SmokeGateway],
    hw_id: str,
    vram_total_mb: int | None,
    clock: Callable[[], float],
) -> tuple[list[SmokeTestResult], float, StartedServer]:
    # Context ladder: start at 8192 and double while VRAM and prompt limits pass.
    max_stable_ctx = 0
    last_started: StartedServer | None = None
    for step_ctx in protocol.ladder.steps:
        started = await server.start(candidate, step_ctx)
        peak = started.vram_peak_mb
        limit = (
            (vram_total_mb - protocol.ladder.vram_reserve_mb) if vram_total_mb is not None else None
        )
        if peak is not None and limit is not None and peak > limit:
            await server.stop()
            break
        max_stable_ctx = started.ctx_tokens
        last_started = started
        # Keep the largest stable context server running for the suite if this is the last step.

    if last_started is None or max_stable_ctx == 0:
        raise RuntimeError(f"{candidate.id}: failed initial context ladder step")

    if last_started.ctx_tokens != max_stable_ctx:
        last_started = await server.start(candidate, max_stable_ctx)

    gateway = gateway_for(candidate, last_started)
    schema = load_smoke_schema()

    # Tool-call parse check over N prompts (DOC3 §P.3.13 step 6)
    tool_ok = 0
    for idx in range(protocol.tool_selection_prompts):
        t_ctx = _SmokeLlmContext(run_id=f"SMK-TOOL-{candidate.id}-{idx}")
        t_msgs = [
            {
                "role": "system",
                "content": "Call read_spec_section with page=1 to inspect the excerpt.",
            },
            {"role": "user", "content": f"Prompt {idx + 1}: read page 1."},
        ]
        try:
            res = await gateway.chat(
                RoleAlias.MID,
                t_msgs,
                tools=_TOOL_SELECT_TOOLS,
                response_schema=None,
                ctx=t_ctx,
                purpose="smoke.extract",
                prompt_version="smoke_tool@v1",
                temperature=0.0,
                data_class=DataClass.INTERNAL,
            )
            if res.tool_calls and res.tool_calls[0].arguments is not None:
                tool_ok += 1
        except Exception:
            pass
    tool_parse_rate = tool_ok / protocol.tool_selection_prompts

    results: list[SmokeTestResult] = []
    for variant in protocol.variants:
        for repeat in range(1, protocol.repeats + 1):
            for case in cases:
                row = await _run_single_case(
                    candidate_id=candidate.id,
                    variant=variant,
                    repeat=repeat,
                    case=case,
                    protocol_hash=protocol_hash,
                    started=last_started,
                    gateway=gateway,
                    server=server,
                    schema=schema,
                    hw_id=hw_id,
                    max_stable_ctx=max_stable_ctx,
                    clock=clock,
                )
                results.append(row)
    await server.stop()
    return results, tool_parse_rate, last_started


async def _run_single_case(
    *,
    candidate_id: str,
    variant: SmokeVariant,
    repeat: int,
    case: SmokeCase,
    protocol_hash: str,
    started: StartedServer,
    gateway: SmokeGateway,
    server: ServerController,
    schema: Mapping[str, Any],
    hw_id: str,
    max_stable_ctx: int,
    clock: Callable[[], float],
) -> SmokeTestResult:
    docs = _SmokeDocumentView(case)
    verifier = Verifier(docs)
    fields_blk = format_fields_block([(f.field, f.description) for f in case.fields])
    pages_blk = format_pages_block([(p.page, p.text) for p in case.pages])

    latency_s1 = 0
    latency_s2: int | None = None
    prompt_tokens = 0
    completion_tokens = 0
    repairs = 0
    parsed: SmokeExtractionOutput | None = None
    json_valid_first = False
    json_valid_after_repair: bool | None = None

    ctx = _SmokeLlmContext(run_id=f"SMK-{candidate_id}-{variant}-r{repeat}-{case.case_id}")
    if variant == "one_step":
        msgs, pver = prompt_messages(
            STEP2_ID,
            {
                "case_id": case.case_id,
                "domain": case.domain,
                "fields_block": fields_blk,
                "source_text": pages_blk,
            },
        )
        t0 = clock()
        try:
            chat_res = await gateway.chat(
                RoleAlias.MID,
                msgs,
                response_schema=SmokeExtractionOutput,
                ctx=ctx,
                purpose="smoke.extract",
                prompt_version=pver,
                two_step=False,
                temperature=0.0,
                data_class=DataClass.INTERNAL,
            )
            latency_s1 = chat_res.latency_ms or max(1, round((clock() - t0) * 1000))
            prompt_tokens = chat_res.tokens_in
            completion_tokens = chat_res.tokens_out
            repairs = chat_res.repairs
            json_valid_first = repairs == 0
            json_valid_after_repair = True
            if chat_res.parsed is not None:
                parsed = SmokeExtractionOutput.model_validate(chat_res.parsed)
        except SchemaInvalid:
            latency_s1 = max(1, round((clock() - t0) * 1000))
            json_valid_first = False
            json_valid_after_repair = False
    else:
        s1_msgs, s1_ver = prompt_messages(
            STEP1_ID,
            {
                "case_id": case.case_id,
                "domain": case.domain,
                "fields_block": fields_blk,
                "pages_block": pages_blk,
            },
        )
        t0 = clock()
        s1_res = await gateway.chat(
            RoleAlias.MID,
            s1_msgs,
            response_schema=None,
            ctx=ctx,
            purpose="smoke.extract",
            prompt_version=s1_ver,
            two_step=False,
            data_class=DataClass.INTERNAL,
        )
        latency_s1 = s1_res.latency_ms or max(1, round((clock() - t0) * 1000))
        prompt_tokens += s1_res.tokens_in
        completion_tokens += s1_res.tokens_out

        s2_msgs, s2_ver = prompt_messages(
            STEP2_ID,
            {
                "case_id": case.case_id,
                "domain": case.domain,
                "fields_block": fields_blk,
                "source_text": s1_res.text or "",
            },
        )
        t1 = clock()
        try:
            s2_res = await gateway.chat(
                RoleAlias.MID,
                s2_msgs,
                response_schema=SmokeExtractionOutput,
                ctx=ctx,
                purpose="smoke.extract",
                prompt_version=s2_ver,
                two_step=False,
                temperature=0.0,
                data_class=DataClass.INTERNAL,
            )
            latency_s2 = s2_res.latency_ms or max(1, round((clock() - t1) * 1000))
            prompt_tokens += s2_res.tokens_in
            completion_tokens += s2_res.tokens_out
            repairs = s2_res.repairs
            json_valid_first = repairs == 0
            json_valid_after_repair = True
            if s2_res.parsed is not None:
                parsed = SmokeExtractionOutput.model_validate(s2_res.parsed)
        except SchemaInvalid:
            latency_s2 = max(1, round((clock() - t1) * 1000))
            json_valid_first = False
            json_valid_after_repair = False

    scores, v_pass, c_total, abstained, dangerous = score_case_output(
        case, parsed, docs=docs, verifier=verifier
    )
    _ = schema  # loaded to keep parity check consistent
    tps = await server.read_metrics_tokens_per_s()
    if tps is None:
        total_s = max(0.001, (latency_s1 + (latency_s2 or 0)) / 1000.0)
        tps = completion_tokens / total_s

    return SmokeTestResult(
        result_id=f"SMKR-{candidate_id}-{variant}-r{repeat}-{case.case_id}",
        protocol_hash=protocol_hash,
        candidate_id=candidate_id,
        variant=variant,
        repeat=repeat,
        hw_id=hw_id,
        case_id=case.case_id,
        case_answerable=case.answerable,
        field_scores=scores,
        json_valid_first=json_valid_first,
        json_valid_after_repair=json_valid_after_repair,
        verifier_pass_claims=v_pass,
        claims_total=c_total,
        abstained=abstained,
        dangerous_error=dangerous,
        latency_ms_step1=latency_s1,
        latency_ms_step2=latency_s2,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        tokens_per_s=round(tps, 2),
        vram_peak_mb=started.vram_peak_mb,
        ctx_tokens=max_stable_ctx,
        chat_format=started.props.chat_format,
    )


async def run_smoke(
    candidates: Sequence[SmokeCandidateEntry],
    *,
    server: ServerController,
    gateway_for: Callable[[SmokeCandidateEntry, StartedServer], SmokeGateway],
    protocol_path: Path = PROTOCOL_PATH,
    lock_path: Path = PROTOCOL_LOCK,
    require_lock: bool = True,
    hardware: Any = None,
    now: datetime | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> SmokeRunOutcome:
    """Execute the full DOC3 §P.3.13 smoke screening across eligible VRAM shortlist."""
    proto, digest = load_protocol(protocol_path)
    if require_lock:
        digest = verify_protocol_lock(protocol_path, lock_path)
    cases = load_smoke_cases(protocol_path, proto)
    hw = hardware if hardware is not None else probe_hardware_profile()
    primaries, stretch = select_candidates_for_vram(candidates, hw.vram_total_mb)

    all_results: list[SmokeTestResult] = []
    tool_rates: dict[str, float] = {}
    server_digest = proto.server_image_digest

    for cand in primaries:
        rows, rate, started = await _run_candidate(
            cand,
            protocol=proto,
            protocol_hash=digest,
            cases=cases,
            server=server,
            gateway_for=gateway_for,
            hw_id=hw.hw_id,
            vram_total_mb=hw.vram_total_mb,
            clock=clock,
        )
        all_results.extend(rows)
        tool_rates[cand.id] = rate
        server_digest = started.server_digest

    decision = decide(
        all_results,
        proto,
        candidates=candidates,
        tool_call_parse_rates=tool_rates,
    )
    if decision.outcome == "try_stretch" and stretch is not None:
        rows, rate, started = await _run_candidate(
            stretch,
            protocol=proto,
            protocol_hash=digest,
            cases=cases,
            server=server,
            gateway_for=gateway_for,
            hw_id=hw.hw_id,
            vram_total_mb=hw.vram_total_mb,
            clock=clock,
        )
        all_results.extend(rows)
        tool_rates[stretch.id] = rate
        decision = decide(
            all_results,
            proto,
            candidates=candidates,
            tool_call_parse_rates=tool_rates,
        )

    prompt_versions = {pid: SMOKE_PROMPTS.get(pid).tag for pid in sorted(SMOKE_PROMPTS.ids())}
    ts = now or datetime.now(UTC)
    report = build_report(
        decision,
        hardware=hw,
        protocol_hash=digest,
        server_digest=server_digest,
        created_at=ts,
        prompt_versions=prompt_versions,
        tool_call_parse_rates=tool_rates,
    )
    return SmokeRunOutcome(decision=decision, report=report, results=all_results)


# Keep LLMGateway referenced for type checking callers constructing SmokeGateway
_ = LLMGateway
