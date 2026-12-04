"""Unit tests for bid_leveling handoff builders, BL-22, CR-02 links_back, and entity binding."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from amber.core.contract import Confidence, Region
from amber.core.contract.evidence import Evidence, Locator
from amber.core.contract.finding import Finding
from amber.core.contract.registries import DataClass, EvidenceSide, EvidenceTier
from amber.core.contract.tasks.bid_leveling import (
    BidEntry,
    ItemSpec,
    NeedBy,
    RatingSpec,
    ScenarioLabel,
    UpstreamResultRef,
)
from amber.core.contract.tasks.compliance import CheckCandidateTask
from amber.core.contract.tasks.lead_time import CheckQuoteTask
from amber.core.contract.tasks.prequal import AssessVendorsTask
from amber.core.contract.tasks.schedule_risk import RunDeliveryScenariosTask
from amber.core.contract.tasks.vendor_discovery import ResolveEntityTask
from amber.specialists.bid_leveling import handoffs as bl_handoffs
from amber.specialists.bid_leveling.models import DeliveryClaimRec, RuleCheck
from amber.specialists.bid_leveling.session import BidLevelingSession


def _dummy_finding(
    fid: str,
    ftype: str,
    payload: dict[str, Any],
    *,
    evidence_ids: list[str] | None = None,
) -> Finding:
    return Finding(
        finding_id=fid,
        subject_key=f"SK-{fid}",
        type=ftype,
        statement=f"{ftype} statement",
        severity="review",
        values=[],
        confidence=Confidence(
            band="medium",
            value=Decimal("0.85"),
            kind="extraction",
            calibration="uncalibrated",
            method="code",
        ),
        evidence_ids=evidence_ids or ["EV-1"],
        payload=payload,
    )


def test_builders_validate_against_real_receiver_models() -> None:
    ho1 = bl_handoffs.build_bl_ho_1(
        candidate_document_ids=["DOC-DS-1"],
        product_ref={"document_id": "DOC-DS-1", "locator": {"page": 1, "bbox": None}},
        bidder_scope_id="SCOPE-B1",
        spec_document_ids=["DOC-SPEC-1"],
        equipment_class="generator_diesel",
        spec_sections=["26 32 13"],
        item_id="ITEM-GEN-1",
        caller_finding_ids=["F-QSUB-1"],
    )
    assert ho1.mode == "same_run"
    assert ho1.reason_code == "BL-HO-1"
    cc = CheckCandidateTask.model_validate(ho1.task)
    assert cc.origin == "bid_alternate"
    assert cc.product_id is None

    ho2_known = bl_handoffs.build_bl_ho_2(
        item_id="ITEM-GEN-1",
        equipment_class="generator_diesel",
        rating_value=Decimal("2000"),
        rating_unit="kW",
        quantity=1,
        spec_section="26 32 13",
        claim_finding_id="F-DC-1",
        delivery_weeks_low=Decimal("22"),
        delivery_weeks_high=Decimal("26"),
        delivery_clock_start="PO_PLACED",
        delivery_clock_phrase="ARO",
        delivery_evidence_id="EV-DEL-1",
        company_id="CMP-1",
        ship_to_region=Region(country="US", iso_3166_2="US-VA"),
    )
    cq_known = CheckQuoteTask.model_validate(ho2_known.task)
    assert cq_known.milestones is not None
    assert cq_known.milestones.start_event == "PO_PLACED"
    assert cq_known.milestones.end_event == "DELIVERED_TO_SITE"

    # D-4 / L-2: UNKNOWN clock start omits milestones completely.
    ho2_unknown = bl_handoffs.build_bl_ho_2(
        item_id="ITEM-GEN-1",
        equipment_class="generator_diesel",
        rating_value=Decimal("2000"),
        rating_unit="kW",
        quantity=1,
        spec_section="26 32 13",
        claim_finding_id="F-DC-2",
        delivery_weeks_low=Decimal("20"),
        delivery_weeks_high=Decimal("24"),
        delivery_clock_start="UNKNOWN",
        delivery_clock_phrase="unspecified",
        delivery_evidence_id="EV-DEL-2",
    )
    assert "milestones" not in ho2_unknown.task
    cq_unknown = CheckQuoteTask.model_validate(ho2_unknown.task)
    assert cq_unknown.milestones is None

    ho3 = bl_handoffs.build_bl_ho_3(
        need_by_date=date(2027, 6, 1),
        schedule_document_id="DOC-SCH-1",
        scenarios=[
            {
                "scenario_label": "SCEN_ALPHA",
                "item_id": "ITEM-GEN-1",
                "company_id": "CMP-1",
                "delivery_weeks_low": Decimal("22"),
                "delivery_weeks_high": Decimal("26"),
                "delivery_clock_start": "PO_PLACED",
                "delivery_clock_phrase": "ARO",
                "delivery_evidence_id": "EV-DEL-1",
                "delivery_finding_id": "F-DC-1",
            }
        ],
        caller_finding_ids=["F-DC-1"],
    )
    sr = RunDeliveryScenariosTask.model_validate(ho3.task)
    assert len(sr.scenarios) == 1
    assert "items" not in ho3.task

    checks: list[RuleCheck] = []
    ho4 = bl_handoffs.build_bl_ho_4(
        criteria_set_id="CS-SEAM",
        criteria_set_hash="sha256:" + "a" * 64,
        company_id="CMP-1",
        legal_name="Acme Power Systems Inc",
        identifiers=[
            {"scheme": "SEC_CIK", "value": "0001234567"},
            {"scheme": "UEI", "value": "SHORT"},
            {"scheme": "UEI", "value": "AB12CD34EF56"},
            {"scheme": "SOS", "jurisdiction": "US-VA", "value": "VA-9988"},
        ],
        source_finding_ids=["F-IN-1"],
        document_ids=["DOC-CRED-1"],
        as_of_date=date(2026, 11, 18),
        bidder_id="BID-A",
        checks_out=checks,
    )
    av = AssessVendorsTask.model_validate(ho4.task)
    assert av.vendors[0].identifiers.uei == "AB12CD34EF56"
    assert len(av.vendors[0].identifiers.registry_refs) == 1
    assert any(c.check_id == "BL-IDMAP" and "SEC_CIK" in c.message for c in checks)

    ho5 = bl_handoffs.build_bl_ho_5(
        bidder_id="BID-B",
        surface_name="Beta Generators LLC",
        source_document_id="DOC-B-COVER",
        source_page=1,
        country="US",
        identifiers=[{"scheme": "SEC_CIK", "value": "0007654321"}],
        caller_finding_ids=["F-UNRES-1"],
    )
    re_task = ResolveEntityTask.model_validate(ho5.task)
    assert re_task.records[0].record_ref == "BID-B"

    rev_req = bl_handoffs.build_review_request(target_finding_ids=["F-1", "F-2"])
    assert rev_req.target_specialist == "reviewer_challenger"
    assert rev_req.tool == "reviewer.review_findings"

    pair_req = bl_handoffs.build_pairwise_challenge(
        comparison_finding_id="F-ORD",
        left_finding_id="F-RNG-A",
        right_finding_id="F-RNG-B",
    )
    assert pair_req.tool == "reviewer.challenge_pairwise"
    assert pair_req.task["question"] == "same_scope"


def test_bl22_rejects_money_and_price_keys_on_outbound_handoffs() -> None:
    with pytest.raises(bl_handoffs.PriceFreeViolationError):
        bl_handoffs.assert_price_free({"note": "Bid amount USD 400,000.00"})

    with pytest.raises(bl_handoffs.PriceFreeViolationError):
        bl_handoffs.build_bl_ho_5(
            bidder_id="BID-Z",
            surface_name="Vendor $450,000.00 Co",
            source_document_id="DOC-Z",
        )


def test_links_back_and_apply_entity_resolved() -> None:
    uref_ho1 = UpstreamResultRef(
        reason_code="BL-HO-1",
        result_id="RES-COMP-1",
        bidder_id="BID-A",
        caller_finding_ids=["F-QSUB-1"],
    )
    f_comp_ok = _dummy_finding(
        "F-VER-1",
        "verdict_compliant",
        {"bidder_id": "BID-A", "caller_finding_ids": ["F-QSUB-1"]},
    )
    assert bl_handoffs.links_back(uref_ho1, [f_comp_ok], our_finding_ids=frozenset({"F-QSUB-1"}))
    f_comp_spoof = _dummy_finding(
        "F-VER-2",
        "verdict_compliant",
        {"bidder_id": "BID-A", "caller_finding_ids": ["F-OTHER"]},
    )
    assert not bl_handoffs.links_back(
        uref_ho1, [f_comp_spoof], our_finding_ids=frozenset({"F-QSUB-1"})
    )

    # BL-HO-3 links back by delivery_evidence_id
    uref_ho3 = UpstreamResultRef(
        reason_code="BL-HO-3",
        result_id="RES-SR-1",
        caller_finding_ids=[],
    )
    f_sr = _dummy_finding(
        "F-SR-1",
        "scenario_result",
        {"delivery_evidence_id": "EV-DEL-A"},
        evidence_ids=["EV-DEL-A"],
    )
    assert bl_handoffs.links_back(
        uref_ho3, [f_sr], our_delivery_evidence_ids=frozenset({"EV-DEL-A"})
    )

    from amber.core.contract.tasks.bid_leveling import LevelBidsTask
    from amber.specialists.bid_leveling.config import default_config_root, load_bl_config

    cfg = load_bl_config(default_config_root())
    task = LevelBidsTask(
        package_id="PKG-1",
        bids=[
            BidEntry(
                bidder_id="BID-B",
                scope_id="SCOPE-B",
                company_id=None,
                document_ids=["DOC-B"],
                bid_date=date(2026, 11, 10),
                currency="USD",
            )
        ],
        item=ItemSpec(
            item_id="ITEM-1",
            equipment_class="generator_diesel",
            rating=RatingSpec(value=Decimal("2000"), unit="kW"),
            quantity=1,
            spec_section="26 32 13",
        ),
        ship_to_region=Region(country="US", iso_3166_2="US-VA"),
        currency_basis="USD",
    )
    session = BidLevelingSession(
        run_id="RUN-1",
        request_id="REQ-1",
        tool="bid_leveling.level_bids",
        package_id="PKG-1",
        task=task,
        cfg=cfg,
        procurement_mode="private",
        as_of=date(2026, 11, 18),
        currency_basis="USD",
        has_price_view=True,
        package_scope_ids=frozenset({"SCOPE-PKG"}),
        all_scope_ids=frozenset({"SCOPE-PKG", "SCOPE-B"}),
        bids_by_id={"BID-B": task.bids[0]},
        delivery_claims={
            "BID-B": DeliveryClaimRec(
                claim_id="DC-1",
                bidder_id="BID-B",
                item_id="ITEM-1",
                quantity=1,
                weeks_low=Decimal("20"),
                weeks_high=Decimal("24"),
                clock_phrase="ARO",
                clock_start="PO_PLACED",
                clock_end="DELIVERED_TO_SITE",
                firmness="firm",
                quote_date=date(2026, 11, 10),
                valid_until=date(2026, 12, 10),
                delivery_evidence_id="EV-DEL-B",
                clock_phrase_evidence_id="EV-CLK-B",
            )
        },
    )
    f_unverified = _dummy_finding(
        "F-ER-0",
        "entity_resolved",
        {"record_ref": "BID-B", "company_id": "CMP-BAD", "identity_status": "UNVERIFIED"},
    )
    assert bl_handoffs.apply_entity_resolved(session, [f_unverified]) == {}
    assert session.bids_by_id["BID-B"].company_id is None

    f_confirmed = _dummy_finding(
        "F-ER-1",
        "entity_resolved",
        {"record_ref": "BID-B", "company_id": "CMP-BETA", "identity_status": "REGISTRY_MATCHED"},
    )
    bound = bl_handoffs.apply_entity_resolved(session, [f_confirmed])
    assert bound == {"BID-B": ("CMP-BETA", "F-ER-1")}
    assert session.bids_by_id["BID-B"].company_id == "CMP-BETA"
    assert session.delivery_claims["BID-B"].company_id == "CMP-BETA"


def test_bl_ho3_gated_by_bl22_and_missing_cand_no_false_bl22() -> None:
    from amber.core.contract.tasks.bid_leveling import LevelBidsTask
    from amber.specialists.bid_leveling.config import default_config_root, load_bl_config
    from amber.specialists.bid_leveling.models import (
        BidderBundle,
        BidTermRec,
        HeldFlags,
        TermFields,
    )
    from amber.specialists.bid_leveling.models import PairVerdict as BlPairVerdict

    cfg = load_bl_config(default_config_root())
    task = LevelBidsTask(
        package_id="PKG-GATE",
        bids=[
            BidEntry(
                bidder_id="BID-PRICED",
                scope_id="SCOPE-P",
                company_id="CMP-P",
                document_ids=["DOC-P"],
                bid_date=date(2026, 11, 10),
                currency="USD",
            ),
            BidEntry(
                bidder_id="BID-CLEAN",
                scope_id="SCOPE-C",
                company_id="CMP-C",
                document_ids=["DOC-C"],
                bid_date=date(2026, 11, 10),
                currency="USD",
            ),
        ],
        item=ItemSpec(
            item_id="ITEM-1",
            equipment_class="generator_diesel",
            rating=RatingSpec(value=Decimal("2000"), unit="kW"),
            quantity=1,
            spec_section="26 32 13",
        ),
        ship_to_region=Region(country="US", iso_3166_2="US-VA"),
        currency_basis="USD",
        need_by_date=NeedBy(date=date(2027, 6, 1), evidence_id="EV-NB-1"),
        schedule_document_id="DOC-SCHED-1",
        scenario_labels=[
            ScenarioLabel(bidder_id="BID-PRICED", scenario_label="SCEN_PRICED"),
            ScenarioLabel(bidder_id="BID-CLEAN", scenario_label="SCEN_CLEAN"),
        ],
    )
    session = BidLevelingSession(
        run_id="RUN-GATE",
        request_id="REQ-GATE",
        tool="bid_leveling.level_bids",
        package_id="PKG-GATE",
        task=task,
        cfg=cfg,
        procurement_mode="private",
        as_of=date(2026, 11, 18),
        currency_basis="USD",
        has_price_view=True,
        package_scope_ids=frozenset({"SCOPE-PKG"}),
        all_scope_ids=frozenset({"SCOPE-PKG", "SCOPE-P", "SCOPE-C"}),
        item=task.item,
        need_by_date=date(2027, 6, 1),
        scenario_labels={"BID-PRICED": "SCEN_PRICED", "BID-CLEAN": "SCEN_CLEAN"},
        bids_by_id={b.bidder_id: b for b in task.bids},
        price_evidence_ids={"EV-PRICED-DEL"},
        bundles={
            "BID-PRICED": BidderBundle(
                bidder_id="BID-PRICED",
                scope_id="SCOPE-P",
                company_id="CMP-P",
                bid_date=date(2026, 11, 10),
                currency="USD",
                terms=(
                    BidTermRec(
                        term_id="T-QSUB",
                        bidder_id="BID-PRICED",
                        taxonomy_code="Q-SUB",
                        taxonomy_status="classified",
                        clause_ids=("CLS-1",),
                        polarity="conditional",
                        fields=TermFields(),
                        agreement=Decimal("1"),
                        evidence_ids=("EV-1",),
                    ),
                ),
                delivery_claim=DeliveryClaimRec(
                    claim_id="DC-P",
                    bidder_id="BID-PRICED",
                    item_id="ITEM-1",
                    quantity=1,
                    weeks_low=Decimal("10"),
                    weeks_high=Decimal("12"),
                    clock_phrase="ARO",
                    clock_start="PO_PLACED",
                    clock_end="DELIVERED_TO_SITE",
                    firmness="firm",
                    quote_date=date(2026, 11, 10),
                    valid_until=date(2026, 12, 10),
                    delivery_evidence_id="EV-PRICED-DEL",
                    clock_phrase_evidence_id="EV-CLK-P",
                ),
                holds=HeldFlags(),
            ),
            "BID-CLEAN": BidderBundle(
                bidder_id="BID-CLEAN",
                scope_id="SCOPE-C",
                company_id="CMP-C",
                bid_date=date(2026, 11, 10),
                currency="USD",
                delivery_claim=DeliveryClaimRec(
                    claim_id="DC-C",
                    bidder_id="BID-CLEAN",
                    item_id="ITEM-1",
                    quantity=1,
                    weeks_low=Decimal("14"),
                    weeks_high=Decimal("16"),
                    clock_phrase="ARO",
                    clock_start="PO_PLACED",
                    clock_end="DELIVERED_TO_SITE",
                    firmness="firm",
                    quote_date=date(2026, 11, 10),
                    valid_until=date(2026, 12, 10),
                    delivery_evidence_id="EV-CLEAN-DEL",
                    clock_phrase_evidence_id="EV-CLK-C",
                ),
                holds=HeldFlags(),
            ),
        },
    )
    ev_map = {
        "EV-PRICED-DEL": Evidence(
            evidence_id="EV-PRICED-DEL",
            tier=EvidenceTier.DOCUMENT_TEXT,
            side=EvidenceSide.CLAIM,
            document_id="DOC-P",
            document_version_hash="sha-p",
            locator=Locator(page=1, bbox=None),
            content_hash="sha-ev-p",
            quote="USD 500,000.00 delivered in 12 weeks",
            data_class=DataClass.PRICE,
            verified=True,
        ),
        "EV-CLEAN-DEL": Evidence(
            evidence_id="EV-CLEAN-DEL",
            tier=EvidenceTier.DOCUMENT_TEXT,
            side=EvidenceSide.CLAIM,
            document_id="DOC-C",
            document_version_hash="sha-c",
            locator=Locator(page=1, bbox=None),
            content_hash="sha-ev-c",
            quote="Delivered in 14 to 16 weeks ARO",
            data_class=DataClass.INTERNAL,
            verified=True,
        ),
    }
    res = bl_handoffs.plan(
        session,
        [],
        pair_verdicts=[
            BlPairVerdict(
                lower="BID-PRICED",
                higher="BID-CLEAN",
                relation="rank_conditional",
                margin_amount=Decimal("1000"),
                reasons=(),
            )
        ],
        evidence_by_id=ev_map,
    )
    # Missing cand_docs on BID-PRICED BL-HO-1 -> DOCUMENT_MISSING open item without BL-22 fail
    bl22_fails = [c for c in res.checks_run if c.check_id == "BL-22" and c.result == "fail"]
    assert len(bl22_fails) == 1  # only from priced BL-HO-2 delivery claim, NOT BL-HO-1
    assert any(o["reason_code"] == "DOCUMENT_MISSING" for o in res.open_items)

    ho2_list = [h for h in res.handoffs if h.reason_code == "BL-HO-2"]
    assert len(ho2_list) == 1
    assert ho2_list[0].task["item"]["bid_delivery_claim"]["evidence_id"] == "EV-CLEAN-DEL"

    ho3_list = [h for h in res.handoffs if h.reason_code == "BL-HO-3"]
    assert len(ho3_list) == 1
    labels = [s["scenario_label"] for s in ho3_list[0].task["scenarios"]]
    assert labels == ["SCEN_CLEAN"]


def test_review_requested_criteria_chunking_and_line_mapping_pairwise() -> None:
    from amber.core.contract.tasks.bid_leveling import LevelBidsTask
    from amber.specialists.bid_leveling.config import default_config_root, load_bl_config
    from amber.specialists.bid_leveling.models import BidderBundle, LeveledRangeRec
    from amber.specialists.bid_leveling.models import PairVerdict as BlPairVerdict

    cfg = load_bl_config(default_config_root())
    task = LevelBidsTask(
        package_id="PKG-REV",
        bids=[
            BidEntry(
                bidder_id="BID-A",
                scope_id="SCOPE-A",
                company_id="CMP-A",
                document_ids=["DOC-A"],
                bid_date=date(2026, 11, 10),
                currency="USD",
            ),
            BidEntry(
                bidder_id="BID-B",
                scope_id="SCOPE-B",
                company_id="CMP-B",
                document_ids=["DOC-B"],
                bid_date=date(2026, 11, 10),
                currency="USD",
            ),
        ],
        item=ItemSpec(
            item_id="ITEM-1",
            equipment_class="generator_diesel",
            rating=RatingSpec(value=Decimal("2000"), unit="kW"),
            quantity=1,
            spec_section="26 32 13",
        ),
        ship_to_region=Region(country="US", iso_3166_2="US-VA"),
        currency_basis="USD",
    )
    session = BidLevelingSession(
        run_id="RUN-REV",
        request_id="REQ-REV",
        tool="bid_leveling.level_bids",
        package_id="PKG-REV",
        task=task,
        cfg=cfg,
        procurement_mode="private",
        as_of=date(2026, 11, 18),
        currency_basis="USD",
        has_price_view=True,
        package_scope_ids=frozenset({"SCOPE-PKG"}),
        all_scope_ids=frozenset({"SCOPE-PKG", "SCOPE-A", "SCOPE-B"}),
        bids_by_id={b.bidder_id: b for b in task.bids},
        bundles={
            "BID-A": BidderBundle(
                bidder_id="BID-A",
                scope_id="SCOPE-A",
                company_id="CMP-A",
                bid_date=date(2026, 11, 10),
                currency="USD",
                leveled_range=LeveledRangeRec(
                    bidder_id="BID-A",
                    base=Decimal("100"),
                    stated_sum=Decimal("0"),
                    est_low=Decimal("0"),
                    est_high=Decimal("0"),
                    low=Decimal("100"),
                    high=Decimal("100"),
                    open=False,
                    unpriced_count=0,
                    computation_id="CMP-A",
                ),
            ),
            "BID-B": BidderBundle(
                bidder_id="BID-B",
                scope_id="SCOPE-B",
                company_id="CMP-B",
                bid_date=date(2026, 11, 10),
                currency="USD",
                leveled_range=LeveledRangeRec(
                    bidder_id="BID-B",
                    base=Decimal("120"),
                    stated_sum=Decimal("0"),
                    est_low=Decimal("0"),
                    est_high=Decimal("0"),
                    low=Decimal("120"),
                    high=Decimal("120"),
                    open=False,
                    unpriced_count=0,
                    computation_id="CMP-B",
                ),
            ),
        },
    )

    lm_a1 = _dummy_finding(
        "F-LM-A1",
        "line_mapping",
        {"bidder_id": "BID-A", "baseline_line_id": "BL-1", "mapping_status": "alternate"},
    )
    lm_b1 = _dummy_finding(
        "F-LM-B1",
        "line_mapping",
        {"bidder_id": "BID-B", "baseline_line_id": "BL-1", "mapping_status": "included"},
    )
    code_rng = _dummy_finding("F-CODE-RNG", "leveled_range", {"bidder_id": "BID-A"})
    code_scr = _dummy_finding("F-CODE-SCR", "price_screen", {"bidder_id": "BID-A"})
    code_ord = _dummy_finding(
        "F-ORD",
        "ordering_statement",
        {
            "ordering": "rank_conditional",
            "rank_robust_to_commercial": False,
            "driving_finding_ids": ["F-LM-A1", "F-LM-B1"],
        },
    )
    adj_p2 = Finding(
        finding_id="F-ADJ-P2",
        subject_key="SK-ADJ-P2",
        type="adjustment",
        statement="P2 plug",
        severity="info",
        values=[],
        confidence=Confidence(
            band="low", value=None, kind="extraction", calibration="uncalibrated", method="code"
        ),
        evidence_ids=["EV-1"],
        payload={"bidder_id": "BID-A", "plug_basis": "P2_owner_estimate"},
    )
    # 45 judgment findings -> must chunk into 2 review_findings handoffs (40 + 6 including adj_p2)
    judgments = [
        Finding(
            finding_id=f"F-J-{idx:02d}",
            subject_key=f"SK-J-{idx:02d}",
            type="qualification",
            statement="judgment",
            severity="review",
            values=[],
            confidence=Confidence(
                band="low", value=None, kind="judgment", calibration="uncalibrated", method="llm"
            ),
            evidence_ids=["EV-1"],
            payload={"bidder_id": "BID-A"},
        )
        for idx in range(45)
    ]
    res = bl_handoffs.plan(
        session,
        [code_rng, code_scr, code_ord, lm_a1, lm_b1, adj_p2, *judgments],
        pair_verdicts=[
            BlPairVerdict(
                lower="BID-A",
                higher="BID-B",
                relation="rank_conditional",
                margin_amount=Decimal("20"),
                reasons=(),
            )
        ],
    )
    rev_ho = [h for h in res.handoffs if h.tool == "reviewer.review_findings"]
    assert len(rev_ho) == 2
    assert len(rev_ho[0].task["target_finding_ids"]) == 40
    assert len(rev_ho[1].task["target_finding_ids"]) == 6
    all_targets = [fid for h in rev_ho for fid in h.task["target_finding_ids"]]
    assert "F-ADJ-P2" in all_targets
    assert "F-CODE-RNG" not in all_targets
    assert "F-CODE-SCR" not in all_targets
    assert "F-ORD" not in all_targets
    assert "assumption" in rev_ho[0].task["check_kinds"]

    pair_ho = [h for h in res.handoffs if h.tool == "reviewer.challenge_pairwise"]
    assert len(pair_ho) == 1
    assert pair_ho[0].task["comparison_finding_id"] == "F-ORD"
    assert pair_ho[0].task["left_ref"]["finding_id"] == "F-LM-A1"
    assert pair_ho[0].task["right_ref"]["finding_id"] == "F-LM-B1"
