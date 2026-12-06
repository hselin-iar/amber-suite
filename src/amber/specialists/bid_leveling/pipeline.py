"""Deterministic pipeline steps for bid_leveling (DOC3 §P.3.5, §P.3.7, ablation A9)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, cast

from rapidfuzz import fuzz

from amber.core.agent import PipelineSpec, Step, UnitState
from amber.core.contract import BidClockPhrase, Locator
from amber.core.contract.evidence import Evidence
from amber.core.contract.registries import DataClass
from amber.core.contract.tasks.bid_leveling import (
    BidDocKind,
    BidLineKind,
    MappingStatus,
    Polarity,
    RequiredBy,
    TaxonomyCode,
)
from amber.core.ingest import load_ingest_config, scan_issues
from amber.core.specialist import RunContext
from amber.core.tools import record_evidence
from amber.specialists.bid_leveling.clarify.templates import render_template
from amber.specialists.bid_leveling.config import BlConfig
from amber.specialists.bid_leveling.domain.money import money_in_text, parse_amount
from amber.specialists.bid_leveling.session import BidLevelingSession
from amber.specialists.bid_leveling.tools import (
    AtomizeClausesArgs,
    AtomizeClausesTool,
    ComputeLevelingArgs,
    ComputeLevelingTool,
    DraftQuestionArgs,
    DraftQuestionTool,
    GetOwnerEstimateLineArgs,
    GetOwnerEstimateLineTool,
    GetPeerLineStatsArgs,
    GetPeerLineStatsTool,
    GetSynonymsArgs,
    GetSynonymsTool,
    ListBidDocsArgs,
    ListBidDocumentsTool,
    MapLineArgs,
    MapLineTool,
    ProposeBaselineLineArgs,
    ProposeBaselineLineTool,
    ProposePlugBasisArgs,
    ProposePlugBasisTool,
    RecordAcknowledgedAddendaTool,
    RecordAddendaArgs,
    RecordBaselineConflictArgs,
    RecordBaselineConflictTool,
    RecordBidderIdentityTool,
    RecordBidLineArgs,
    RecordBidLineTool,
    RecordBidStructureArgs,
    RecordBidStructureTool,
    RecordDeliveryClaimArgs,
    RecordDeliveryClaimTool,
    RecordIdentityArgs,
    RecordSupersessionArgs,
    RecordSupersessionTool,
    RecordTermArgs,
    RecordTermTool,
)

__all__ = ["PIPELINES"]

_ADDENDUM_RE = re.compile(r"\baddend(?:um|a)\s*(?:#|no\.?)?\s*(\d+)\b", re.IGNORECASE)
_WEEKS_RANGE_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:-|to|\u2013)\s*(\d+(?:\.\d+)?)\s*weeks?",
    re.IGNORECASE,
)
_WEEKS_SINGLE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*weeks?", re.IGNORECASE)
_DAYS_RE = re.compile(r"\bvalid\s+(?:for\s+)?(\d+)\s+(business\s+)?days\b", re.IGNORECASE)
_SUPERSEDE_RE = re.compile(r"\bsupersed(?:es|ed)\b", re.IGNORECASE)
_SPEC_REF_RE = re.compile(r"\b\d{2}\s+\d{2}\s+\d{2}(?:\.\d{2})?\b")


def _cite_doc(
    session: BidLevelingSession,
    ctx: RunContext,
    document_id: str,
    *,
    page: int = 1,
    quote: str | None = None,
    data_class: DataClass = DataClass.INTERNAL,
    side: str = "bid",
    tier: str | None = None,
) -> Evidence:
    char_span: tuple[int, int] | None = None
    try:
        pg = ctx.docs.page(document_id, page)
        ptext = pg.text
        pos = ptext.find(quote) if quote else -1
        if quote and pos >= 0:
            raw_start, raw_end = pos, pos + len(quote)
        else:
            raw_start, raw_end = 0, min(len(ptext), max(1, len(quote or "") or 80))
        spanned = [t.char_span for t in pg.tokens if t.char_span is not None]
        if spanned:
            starts = [sp[0] for sp in spanned if sp[0] <= raw_start]
            ends = [sp[1] for sp in spanned if sp[1] >= raw_end]
            s_idx = max(starts) if starts else spanned[0][0]
            e_idx = min(ends) if ends else spanned[-1][1]
            if e_idx <= s_idx:
                s_idx, e_idx = spanned[0][0], spanned[-1][1]
            char_span = (s_idx, e_idx)
        elif ptext and raw_end > raw_start:
            char_span = (raw_start, raw_end)
    except Exception:
        char_span = None
    ev = ctx.docs.cite(
        document_id,
        Locator(page=page, bbox=None, char_span=char_span),
        quote=quote,
        data_class=data_class,
        side=side,
        tier=tier,
    )
    record_evidence(ev)
    session.recorded_evidence[ev.evidence_id] = ev
    if data_class == DataClass.PRICE:
        session.price_evidence_ids.add(ev.evidence_id)
    return ev


def _guess_doc_kind(doc_type: str, text: str) -> tuple[BidDocKind, bool]:
    low = f"{doc_type} {text[:400]}".casefold()
    if "terms" in low or "conditions" in low:
        return "terms_and_conditions", False
    if "qualification" in low or "clarification" in low or "exception" in low:
        return "qualification_letter", False
    if "price" in low or "bid form" in low or "schedule of values" in low:
        return "price_form", True
    if "quote" in low or "proposal" in low:
        return "quote_letter", True
    if "cover" in low:
        return "cover_letter", False
    return "other", False


def _match_taxonomy_code(
    text: str, cfg: BlConfig
) -> tuple[TaxonomyCode | None, Polarity, dict[str, Any]]:
    low = text.casefold()
    for code_str, entry in cfg.synonyms.items():
        if any(p.casefold() in low for p in entry.phrases):
            pol: Polarity = "conditional" if code_str.startswith(("C-", "Q-")) else "excluded"
            fields: dict[str, Any] = {}
            if code_str == "C-ESC":
                fields = {"cites_lme": "lme" in low or "metal exchange" in low}
            elif code_str == "C-LD":
                fields = {"present": True}
            elif code_str == "C-PAY":
                fields = {"schedule": [{"milestone": "stated"}]}
            return code_str, pol, fields  # type: ignore[return-value]
    if "escalation" in low or "ppi" in low or "index" in low:
        return "C-ESC", "conditional", {"cites_lme": "lme" in low}
    if "valid" in low and ("day" in low or "until" in low or "expire" in low):
        return "C-VAL", "conditional", {}
    if "liquidated damage" in low:
        return "C-LD", "conditional", {"present": True}
    if "terms and conditions" in low:
        return "C-TERMS", "conditional", {}
    if "alternate" in low:
        return "Q-DEV", "conditional", {}
    return None, "conditional", {}


def _detect_clock_phrase(text: str) -> BidClockPhrase:
    low = text.casefold()
    if "approved drawing" in low or "submittal approval" in low:
        return "after_approved_drawings"
    if "after release" in low or "release for manufacturing" in low:
        return "after_release"
    if "aro" in low or "after receipt of order" in low or "after po" in low:
        return "ARO"
    return "unspecified"


async def _baseline_step(ctx: RunContext, state: UnitState) -> dict[str, Any]:
    session = state.data
    if not isinstance(session, BidLevelingSession):
        raise TypeError("UnitState.data must be BidLevelingSession")
    if not session.needs_build_baseline:
        return {"skipped_fresh_baseline": True, "lines": len(session.baseline_lines)}

    proposer = ProposeBaselineLineTool(session)
    superseder = RecordSupersessionTool(session)
    conflicter = RecordBaselineConflictTool(session)

    # Read owner estimate lines only when access.price_view is True (blocked on baseline builds).
    if ctx.access.price_view and session.owner_estimate_document_id:
        est_id = session.owner_estimate_document_id
        for pno in range(1, ctx.docs.page_count(est_id) + 1):
            ptext = ctx.docs.page(est_id, pno).text
            for raw_ln in ptext.splitlines():
                line = raw_ln.strip()
                if not line or ":" not in line:
                    continue
                lhs, rhs = line.split(":", 1)
                parsed = parse_amount(rhs.strip(), currency_hint=session.currency_basis)
                if parsed is not None:
                    ev = _cite_doc(
                        session,
                        ctx,
                        est_id,
                        page=pno,
                        quote=line,
                        data_class=DataClass.PRICE,
                        side="owner_estimate",
                    )
                    key = lhs.strip()
                    if key.casefold() == "total":
                        session.owner_estimate_total = parsed.amount
                    else:
                        session.owner_estimate_by_line[key] = parsed.amount
                        session.owner_estimate_evidence_by_line[key] = ev.evidence_id

    # Extract baseline requirements from package scope documents (never bid docs).
    addenda_docs: dict[str, int] = {}
    task_addenda = getattr(session.task, "addenda_log", None) or ()
    for ad in task_addenda:
        addenda_docs[str(ad.document_id)] = int(ad.addendum_no)
        if ad.addendum_no not in session.addenda_issued:
            session.addenda_issued = tuple(sorted([*session.addenda_issued, int(ad.addendum_no)]))

    # Pre-AgentLoop pass 1 may already have proposed baseline lines.
    if not session.baseline_lines:
        lines_by_spec: dict[str, list[tuple[str, str, str, str]]] = {}
        for doc_id in session.scope_doc_ids:
            if doc_id not in ctx.request.document_ids:
                continue
            doc_rec = ctx.docs.document(doc_id)
            if doc_rec.scope_id not in ctx.scope_ids:
                continue
            is_add = doc_id in addenda_docs
            req_by: RequiredBy = (
                "addendum"
                if is_add
                else ("rfq" if "rfq" in doc_rec.doc_type.casefold() else "spec")
            )
            for pno in range(1, ctx.docs.page_count(doc_id) + 1):
                page = ctx.docs.page(doc_id, pno)
                for raw_ln in page.text.splitlines():
                    line = raw_ln.strip()
                    if (
                        not line
                        or line.startswith("#")
                        or (money_in_text(line) and not ctx.access.price_view)
                    ):
                        continue
                    m = _SPEC_REF_RE.search(line)
                    spec_ref = (
                        m.group(0)
                        if m
                        else (session.item.spec_section if session.item else "00 00 00")
                    )
                    ev = _cite_doc(
                        session,
                        ctx,
                        doc_id,
                        page=pno,
                        quote=line,
                        data_class=DataClass.INTERNAL,
                        side="baseline",
                    )
                    res = await proposer.run(
                        ProposeBaselineLineArgs(
                            text=line,
                            spec_ref=spec_ref,
                            required_by=req_by,
                            item_ids=[session.item.item_id] if session.item else [],
                            evidence_ids=[ev.evidence_id],
                        ),
                        ctx,
                    )
                    prior = lines_by_spec.setdefault(spec_ref, [])
                    if is_add and _SUPERSEDE_RE.search(line) and prior:
                        prev_lid, _prev_doc, _prev_req, _prev_ev = prior[-1]
                        await superseder.run(
                            RecordSupersessionArgs(
                                line_id=prev_lid,
                                superseded_by_line_id=res.line_id,
                                addendum_document_id=doc_id,
                                evidence_ids=[ev.evidence_id],
                            ),
                            ctx,
                        )
                    elif (
                        not is_add
                        and prior
                        and prior[-1][2] != req_by
                        and "conflict" in line.casefold()
                    ):
                        prev_lid, _pdoc, _preq, prev_ev = prior[-1]
                        await confirmer_run(
                            conflicter,
                            ctx,
                            [prev_lid, res.line_id],
                            "spec_vs_rfq",
                            [prev_ev, ev.evidence_id],
                        )
                    prior.append((res.line_id, doc_id, req_by, ev.evidence_id))

    # Map owner estimate keys (spec_ref or line substring) to real baseline_line_id.
    remapped: dict[str, Decimal] = {}
    remapped_evs: dict[str, str] = {}
    for k, amt in session.owner_estimate_by_line.items():
        if k in session.baseline_lines:
            remapped[k] = amt
            if k in session.owner_estimate_evidence_by_line:
                remapped_evs[k] = session.owner_estimate_evidence_by_line[k]
        else:
            for lid, bline in session.baseline_lines.items():
                if bline.superseded_by is None and (
                    k.casefold() in bline.text.casefold() or k == bline.spec_ref
                ):
                    remapped[lid] = amt
                    if k in session.owner_estimate_evidence_by_line:
                        remapped_evs[lid] = session.owner_estimate_evidence_by_line[k]
                    break
    if remapped:
        session.owner_estimate_by_line.update(remapped)
        session.owner_estimate_evidence_by_line.update(remapped_evs)

    return {"baseline_id": session.baseline_id, "lines": len(session.baseline_lines)}


async def confirmer_run(
    tool: RecordBaselineConflictTool,
    ctx: RunContext,
    line_ids: list[str],
    variant: Literal["spec_vs_drawing", "spec_vs_rfq", "addendum_vs_base", "internal"],
    evidence_ids: list[str],
) -> None:
    await tool.run(
        RecordBaselineConflictArgs(line_ids=line_ids, variant=variant, evidence_ids=evidence_ids),
        ctx,
    )


async def _bidder_unit_step(ctx: RunContext, state: UnitState) -> dict[str, Any]:
    session = state.data
    if not isinstance(session, BidLevelingSession):
        raise TypeError("UnitState.data must be BidLevelingSession")
    bidder_id = state.unit_id
    bid = session.bids_by_id[bidder_id]

    list_res = await ListBidDocumentsTool(session).run(ListBidDocsArgs(bidder_id=bidder_id), ctx)
    struct_tool = RecordBidStructureTool(session)
    ident_tool = RecordBidderIdentityTool(session)
    add_tool = RecordAcknowledgedAddendaTool(session)
    line_tool = RecordBidLineTool(session)
    atom_tool = AtomizeClausesTool(session)
    syn_tool = GetSynonymsTool(session)
    term_tool = RecordTermTool(session)
    del_tool = RecordDeliveryClaimTool(session)
    map_tool = MapLineTool(session)

    # Scan intake issues + BL-10 injection / hidden text per bidder document.
    from amber.core.contract.tasks.bid_leveling import DocIntake, IntakeProblem

    has_existing_work = bool(session.bid_lines.get(bidder_id) or session.mappings.get(bidder_id))
    intakes: list[DocIntake] = []
    all_problems: list[IntakeProblem] = []
    ingest_cfg = load_ingest_config()
    for doc_info in list_res.documents:
        did = doc_info.document_id
        doc_rec = ctx.docs.document(did)
        problems: list[IntakeProblem] = []
        if doc_rec.path:
            doc_path = Path(doc_rec.path)
            if doc_path.exists():
                for issue in scan_issues(doc_rec, doc_path, ingest_cfg):
                    if "hidden" in issue.kind:
                        session.injection_hits.setdefault(bidder_id, []).append(
                            {
                                "document_id": did,
                                "locator": {"page": issue.page_no, "bbox": issue.bbox},
                                "quote": "[hidden_text]",
                                "pattern_id": issue.kind,
                            }
                        )
                    elif issue.kind == "page_unreadable" and "unreadable" not in problems:
                        problems.append("unreadable")
        pages_text: list[str] = []
        for pno in range(1, doc_info.pages + 1):
            pdata = ctx.docs.page(did, pno)
            pages_text.append(pdata.text)
            low_p = pdata.text.casefold()
            for pat in session.cfg.injection_patterns:
                idx = low_p.find(pat.casefold())
                if idx >= 0:
                    snippet = pdata.text[idx : idx + 200].strip() or pat
                    session.injection_hits.setdefault(bidder_id, []).append(
                        {
                            "document_id": did,
                            "locator": {"page": pno, "bbox": None},
                            "quote": snippet[:200],
                            "pattern_id": pat,
                        }
                    )
        joined = "\n".join(pages_text)
        kind, governs = _guess_doc_kind(doc_rec.doc_type, joined)
        if not joined.strip():
            problems.append("unreadable")
        if kind == "price_form" and not money_in_text(joined) and "total" not in joined.casefold():
            problems.append("blank_price_form")
        if "unsigned" in joined.casefold():
            problems.append("unsigned")
        if (
            kind != "terms_and_conditions"
            and "terms and conditions" in joined.casefold()
            and not any(
                _guess_doc_kind(
                    ctx.docs.document(d.document_id).doc_type,
                    ctx.docs.page(d.document_id, 1).text,
                )[0]
                == "terms_and_conditions"
                for d in list_res.documents
            )
        ):
            problems.append("tcs_referenced_not_supplied")
        readable = bool(joined.strip()) and ("unreadable" not in problems)
        signed = False if "unsigned" in problems else None
        has_price = money_in_text(joined)
        all_problems.extend(problems)
        intakes.append(
            DocIntake(
                document_id=did,
                doc_kind=kind,
                pages=doc_info.pages,
                readable=readable,
                signed=signed,
                has_price_evidence=has_price,
            )
        )
        if not has_existing_work:
            ev_s = _cite_doc(
                session,
                ctx,
                did,
                page=1,
                quote=next((ln.strip() for ln in joined.splitlines() if ln.strip()), did),
                data_class=DataClass.INTERNAL,
                side="bid",
            )
            await struct_tool.run(
                RecordBidStructureArgs(
                    bidder_id=bidder_id,
                    document_id=did,
                    doc_kind=kind,
                    governs=governs,
                    evidence_ids=[ev_s.evidence_id],
                ),
                ctx,
            )

    session.doc_intakes[bidder_id] = intakes
    if all_problems:
        dedup_probs: list[IntakeProblem] = []
        for p in all_problems:
            if p not in dedup_probs:
                dedup_probs.append(p)
        session.intake_problems[bidder_id] = dedup_probs
    if session.injection_hits.get(bidder_id):
        # BL-10: halt extraction for injection-hit bidder.
        return {"bidder_id": bidder_id, "held_injection": True}

    if not has_existing_work:
        for doc_info in list_res.documents:
            did = doc_info.document_id
            for pno in range(1, doc_info.pages + 1):
                ptext = ctx.docs.page(did, pno).text
                # Header identity (price-free)
                if bidder_id not in session.identities:
                    for raw_ln in ptext.splitlines():
                        ln = raw_ln.strip()
                        if ln.casefold().startswith("vendor:") or ln.casefold().startswith(
                            "company:"
                        ):
                            name_val = ln.split(":", 1)[1].strip()
                            if name_val and not money_in_text(name_val):
                                ev_id = _cite_doc(
                                    session,
                                    ctx,
                                    did,
                                    page=pno,
                                    quote=ln,
                                    data_class=DataClass.INTERNAL,
                                    side="bid",
                                )
                                await ident_tool.run(
                                    RecordIdentityArgs(
                                        bidder_id=bidder_id,
                                        surface_name=name_val,
                                        source_document_id=did,
                                        source_page=pno,
                                        evidence_ids=[ev_id.evidence_id],
                                    ),
                                    ctx,
                                )
                                break
                # Acknowledged addenda
                add_nums = [int(m.group(1)) for m in _ADDENDUM_RE.finditer(ptext)]
                if add_nums:
                    ev_ad = _cite_doc(
                        session,
                        ctx,
                        did,
                        page=pno,
                        quote=next(
                            (ln.strip() for ln in ptext.splitlines() if _ADDENDUM_RE.search(ln)),
                            ptext[:120],
                        ),
                        data_class=DataClass.INTERNAL,
                        side="bid",
                    )
                    await add_tool.run(
                        RecordAddendaArgs(
                            bidder_id=bidder_id,
                            addendum_nos=add_nums,
                            evidence_ids=[ev_ad.evidence_id],
                        ),
                        ctx,
                    )

                # Price lines from tables & delimited text
                for raw_ln in ptext.splitlines():
                    ln = raw_ln.strip()
                    if not ln or not money_in_text(ln):
                        continue
                    amt_match = re.search(r"((?:US\$|\$|USD|EUR|GBP)\s*[\d,]+(?:\.\d+)?)", ln, re.I)
                    if amt_match is None:
                        continue
                    amt_txt = amt_match.group(1)
                    low_ln = ln.casefold()
                    is_tot = "stated total" in low_ln or low_ln.startswith("total:")
                    kind_ln: BidLineKind = (
                        "alternate"
                        if "alternate" in low_ln
                        else (
                            "adder"
                            if "adder" in low_ln
                            else ("deduct" if "deduct" in low_ln else "price_line")
                        )
                    )
                    ev_p = _cite_doc(
                        session,
                        ctx,
                        did,
                        page=pno,
                        quote=ln,
                        data_class=DataClass.PRICE,
                        side="bid",
                    )
                    matched_bl: str | None = None
                    best_score = 0.0
                    for lid, bline in session.baseline_lines.items():
                        if bline.superseded_by is not None:
                            continue
                        sc = fuzz.token_set_ratio(ln.casefold(), bline.text.casefold())
                        if sc >= session.cfg.mapping_token_set_min and sc > best_score:
                            best_score = sc
                            matched_bl = lid
                    await line_tool.run(
                        RecordBidLineArgs(
                            bidder_id=bidder_id,
                            kind=kind_ln,
                            amount=amt_txt,
                            currency=bid.currency,
                            baseline_line_id=matched_bl,
                            is_stated_total=is_tot,
                            evidence_ids=[ev_p.evidence_id],
                        ),
                        ctx,
                    )

                # Clauses
                atom_res = await atom_tool.run(
                    AtomizeClausesArgs(
                        bidder_id=bidder_id,
                        document_id=did,
                        page_range=(pno, pno),
                    ),
                    ctx,
                )
                for cl in atom_res.clauses:
                    code, pol, fields = _match_taxonomy_code(cl.text, session.cfg)
                    if code is None:
                        continue
                    ev_c = _cite_doc(
                        session,
                        ctx,
                        did,
                        page=pno,
                        quote=cl.text,
                        data_class=DataClass.INTERNAL,
                        side="bid",
                    )
                    cat_tag: str | None = None
                    if code == "X-OFL" and "crane" in cl.text.casefold():
                        cat_tag = "X-OFL:crane_lift"
                    elif code == "X-WAR" and "ofci" in cl.text.casefold():
                        cat_tag = "X-WAR:ofci"
                    elif code == "X-ACC":
                        cat_tag = "X-ACC:required_by_spec"
                    elif code == "X-FLD":
                        cat_tag = "X-FLD"

                    await term_tool.run(
                        RecordTermArgs(
                            bidder_id=bidder_id,
                            taxonomy_code=code,
                            polarity=pol,
                            fields=fields,
                            clause_ids=[cl.clause_id],
                            category_tag=cat_tag,
                            evidence_ids=[ev_c.evidence_id],
                        ),
                        ctx,
                    )
                    if (
                        code == "C-DEL"
                        or _WEEKS_RANGE_RE.search(cl.text)
                        or _WEEKS_SINGLE_RE.search(cl.text)
                    ):
                        mr = _WEEKS_RANGE_RE.search(cl.text)
                        ms = _WEEKS_SINGLE_RE.search(cl.text)
                        if mr:
                            w_lo, w_hi = Decimal(mr.group(1)), Decimal(mr.group(2))
                        elif ms:
                            w_lo = Decimal(ms.group(1))
                            w_hi = w_lo
                        else:
                            w_lo, w_hi = Decimal("20"), Decimal("24")
                        phrase = _detect_clock_phrase(cl.text)
                        low_cl = cl.text.casefold()
                        end_cls: Literal["ex_works_ship", "delivered", "other"] = (
                            "ex_works_ship"
                            if "ex-works" in low_cl or "ship" in low_cl
                            else ("delivered" if "deliver" in low_cl else "other")
                        )
                        await del_tool.run(
                            RecordDeliveryClaimArgs(
                                bidder_id=bidder_id,
                                weeks_low=w_lo,
                                weeks_high=w_hi,
                                clock_phrase=phrase,
                                end_class=end_cls,
                                firmness="estimate",
                                delivery_evidence_id=ev_c.evidence_id,
                                clock_phrase_evidence_id=ev_c.evidence_id,
                                evidence_ids=[ev_c.evidence_id],
                            ),
                            ctx,
                        )

        # Logged synonym sweep across all bidder documents before mapping (BL-11)
        last_sweep_ref = ""
        for tax_code in sorted(session.cfg.synonyms):
            sres = await syn_tool.run(
                GetSynonymsArgs(bidder_id=bidder_id, taxonomy_code=tax_code),  # type: ignore[arg-type]
                ctx,
            )
            last_sweep_ref = sres.sweep_log_ref

        # Map active baseline lines for this bidder
        b_lines = session.bid_lines.get(bidder_id, ())
        b_terms = session.terms.get(bidder_id, ())
        b_clauses = {c.clause_id: c.text for c in session.clauses.get(bidder_id, ())}
        for lid, bline in sorted(session.baseline_lines.items()):
            if bline.superseded_by is not None:
                continue
            matched_line_ids = [ln.bid_line_id for ln in b_lines if ln.baseline_line_id == lid]
            matched_term_ids: list[str] = []
            excl_hit = False
            alt_hit = False
            cond_hit = False
            for trm in b_terms:
                if trm.taxonomy_code and bline.taxonomy_family == trm.taxonomy_code:
                    matched_term_ids.append(trm.term_id)
                else:
                    ctext = " ".join(b_clauses.get(cid, "") for cid in trm.clause_ids)
                    if (
                        fuzz.token_set_ratio(ctext.casefold(), bline.text.casefold())
                        >= session.cfg.mapping_token_set_min
                    ):
                        matched_term_ids.append(trm.term_id)
                if trm.term_id in matched_term_ids:
                    if trm.polarity == "excluded":
                        excl_hit = True
                    elif trm.taxonomy_code in ("Q-DEV", "Q-SUB"):
                        alt_hit = True
                    else:
                        cond_hit = True

            if alt_hit:
                mstat: MappingStatus = "alternate"
            elif matched_line_ids and not excl_hit:
                mstat = "conditional" if cond_hit else "included"
            elif excl_hit:
                mstat = "excluded"
            elif cond_hit:
                mstat = "conditional"
            else:
                mstat = "silent"

            await map_tool.run(
                MapLineArgs(
                    baseline_line_id=lid,
                    bidder_id=bidder_id,
                    status=mstat,
                    bid_line_ids=matched_line_ids,
                    term_ids=matched_term_ids,
                    sweep_log_ref=last_sweep_ref if mstat == "silent" else None,
                ),
                ctx,
            )

    return {
        "bidder_id": bidder_id,
        "lines": len(session.bid_lines.get(bidder_id, ())),
        "mappings": len(session.mappings.get(bidder_id, {})),
    }


async def _plug_step(ctx: RunContext, state: UnitState) -> dict[str, Any]:
    session = state.data
    if not isinstance(session, BidLevelingSession):
        raise TypeError("UnitState.data must be BidLevelingSession")
    est_tool = GetOwnerEstimateLineTool(session)
    peer_tool = GetPeerLineStatsTool(session)
    plug_tool = ProposePlugBasisTool(session)
    comp_tool = ComputeLevelingTool(session)

    computed: list[str] = []
    for bidder_id in sorted(session.bids_by_id):
        b_maps = session.mappings.get(bidder_id, {})
        existing_props = session.plug_proposals.get(bidder_id, {})
        for lid, mp in sorted(b_maps.items()):
            if mp.status not in ("silent", "excluded", "conditional"):
                continue
            if mp.bid_line_ids or lid in existing_props:
                continue
            est = await est_tool.run(GetOwnerEstimateLineArgs(baseline_line_id=lid), ctx)
            if est.found:
                await plug_tool.run(
                    ProposePlugBasisArgs(
                        bidder_id=bidder_id,
                        baseline_line_id=lid,
                        basis="P2_owner_estimate",
                        ref=est.evidence_id or f"OE-{lid}",
                        evidence_ids=[est.evidence_id] if est.evidence_id else [],
                    ),
                    ctx,
                )
                continue
            peers = await peer_tool.run(
                GetPeerLineStatsArgs(baseline_line_id=lid, exclude_bidder_id=bidder_id), ctx
            )
            if not peers.suppressed:
                await plug_tool.run(
                    ProposePlugBasisArgs(
                        bidder_id=bidder_id,
                        baseline_line_id=lid,
                        basis="P3_peer_priced",
                        ref=f"PEER-{lid}",
                    ),
                    ctx,
                )
        await comp_tool.run(ComputeLevelingArgs(bidder_id=bidder_id), ctx)
        computed.append(bidder_id)

    return {"plug_bidders": computed}


async def _draft_step(ctx: RunContext, state: UnitState) -> dict[str, Any]:
    session = state.data
    if not isinstance(session, BidLevelingSession):
        raise TypeError("UnitState.data must be BidLevelingSession")
    bidder_id = state.unit_id
    if any(d.bidder_id == bidder_id and d.status == "draft" for d in session.drafts):
        return {"bidder_id": bidder_id, "drafted": 1}

    summary = session.draft_source_summaries.get(bidder_id, {})
    issues = summary.get("issues") or [
        {
            "issue_kind": "line_silent",
            "finding_id": f"F-ISS-{bidder_id}",
            "fields": {"line_ref": "BLN-001", "line_summary": "specified equipment"},
        }
    ]
    drafter = DraftQuestionTool(session)
    for iss in issues:
        ikind = str(iss.get("issue_kind", "line_silent"))
        entry = session.cfg.clarify_templates.get(ikind)
        tpl_id = entry.template_id if entry else "tpl_line_silent"
        fields_raw = iss.get("fields")
        fields_map: Mapping[str, Any] = (
            cast(Mapping[str, Any], fields_raw) if isinstance(fields_raw, Mapping) else {}
        )
        raw_fields = {str(k): str(v) for k, v in fields_map.items()}
        text = (
            render_template(session.cfg, ikind, **raw_fields)
            if entry is not None
            else f"Please clarify {ikind} in your proposal."
        )
        await drafter.run(
            DraftQuestionArgs(
                bidder_id=bidder_id,
                issue_finding_id=str(iss.get("finding_id", f"F-ISS-{bidder_id}")),
                template_id=tpl_id,
                template_set_version=session.cfg.clarify_version,
                text=text,
            ),
            ctx,
        )
    return {"bidder_id": bidder_id, "drafted": len(issues)}


_BASELINE_SPEC = PipelineSpec(
    phases={
        "baseline": (Step("build_baseline", _baseline_step),),
    }
)

_LEVEL_SPEC = PipelineSpec(
    phases={
        "baseline": (Step("build_baseline", _baseline_step),),
        "bidder": (Step("level_bidder", _bidder_unit_step),),
        "plug": (Step("plug_and_compute", _plug_step),),
    }
)

_DRAFT_SPEC = PipelineSpec(
    phases={
        "draft": (Step("draft_questions", _draft_step),),
    }
)

PIPELINES: dict[str, PipelineSpec] = {
    "bid_leveling.build_scope_baseline": _BASELINE_SPEC,
    "bid_leveling.level_bids": _LEVEL_SPEC,
    "bid_leveling.draft_clarification_pack": _DRAFT_SPEC,
}
