"""Plans and the cycle check (DOC3-overall §3.8 testing: cycle rejection)."""

from __future__ import annotations

import pytest

from amber.core.contract.registries import ErrorCode
from amber.core.coordinator.plans import ASSESS_PACKAGE, CycleRejected, Node, Plan, node_id_for
from amber.core.errors import map_exception
from tests.integration.coordinator.harness import request


def node(specialist: str, tool: str, label: str = "x", deps: tuple[str, ...] = ()) -> Node:
    task = {"label": label}
    return Node(node_id_for(specialist, tool, task), specialist, tool, task, deps)  # type: ignore[arg-type]


def test_a_specialist_call_cycle_in_one_run_is_rejected() -> None:
    plan = Plan()
    comp = node("spec_submittal_compliance", "compliance.check")
    pd = node("product_discovery", "product_discovery.find_alternatives")
    plan.add(comp)
    plan.add(pd, parent=comp.node_id, kind="handoff")
    back = node("spec_submittal_compliance", "compliance.check", label="candidate")
    with pytest.raises(CycleRejected, match="specialist call graph has a cycle"):
        plan.add(back, parent=pd.node_id, kind="handoff")
    # rolled back: the plan is unchanged and still valid
    assert set(plan.nodes) == {comp.node_id, pd.node_id}
    assert len(plan.edges) == 1
    plan.check()


def test_the_same_seam_as_a_follow_up_is_not_a_cycle() -> None:
    plan = Plan()
    comp = node("spec_submittal_compliance", "compliance.check")
    pd = node("product_discovery", "product_discovery.find_alternatives")
    plan.add(comp)
    plan.add(pd, parent=comp.node_id, kind="follow_up")
    back = node("spec_submittal_compliance", "compliance.check", label="candidate")
    plan.add(back, parent=pd.node_id, kind="handoff")
    assert len(plan.nodes) == 3
    # a follow-up edge adds no dependency inside the run
    assert plan.nodes[pd.node_id].depends_on == ()


def test_a_node_graph_cycle_is_rejected() -> None:
    a = node("lead_time_prediction", "lead_time.estimate", deps=("N-B",))
    b = Node("N-B", "schedule_delivery_risk", "schedule_risk.assess", {}, (a.node_id,))
    plan = Plan(nodes={a.node_id: a, b.node_id: b})
    with pytest.raises(CycleRejected, match="node graph has a cycle"):
        plan.check()


def test_a_dependency_on_an_unknown_node_is_rejected() -> None:
    plan = Plan(nodes={"N-1": Node("N-1", "bid_leveling", "bid_leveling.level_bids", {}, ("N-X",))})
    with pytest.raises(CycleRejected, match="unknown node"):
        plan.check()


def test_cycle_rejected_maps_to_its_error_code() -> None:
    mapping = map_exception(CycleRejected("x"))
    assert mapping.code == ErrorCode.CYCLE_REJECTED
    assert mapping.retryable is False


def test_a_repeated_handoff_reuses_the_node() -> None:
    plan = Plan()
    bl = node("bid_leveling", "bid_leveling.level_bids")
    lt = node("lead_time_prediction", "lead_time.estimate")
    plan.add(bl)
    assert plan.add(lt, parent=bl.node_id, kind="handoff") is not None
    assert plan.add(lt, parent=bl.node_id, kind="handoff") is None
    assert len(plan.nodes) == 2
    assert len(plan.edges) == 1


def test_order_respects_dependencies() -> None:
    plan = Plan()
    bl = node("bid_leveling", "bid_leveling.level_bids")
    lt = node("lead_time_prediction", "lead_time.estimate")
    sr = node("schedule_delivery_risk", "schedule_risk.assess")
    plan.add(bl)
    plan.add(lt, parent=bl.node_id, kind="handoff")
    plan.add(sr, parent=lt.node_id, kind="handoff")
    assert [n.specialist for n in plan.order()] == [
        "bid_leveling",
        "lead_time_prediction",
        "schedule_delivery_risk",
    ]


def test_assess_package_template_is_large_and_acyclic() -> None:
    plan = ASSESS_PACKAGE.build(request(task={"label": "pkg"}))
    assert ASSESS_PACKAGE.size == "large"
    assert [(n.specialist, n.tool) for n in plan.nodes.values()] == [
        ("bid_leveling", "bid_leveling.level_bids")
    ]
    plan.check()
