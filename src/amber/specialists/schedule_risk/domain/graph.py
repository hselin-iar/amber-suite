"""Deterministic graph analysis (cycles and open ends) via networkx (DOC3 §P.3.2)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, cast

import networkx as nx

from amber.specialists.schedule_risk.models import Activity, Relationship

__all__ = ["build_digraph", "find_cycles", "orphan_activities"]


def build_digraph(rels: Iterable[Relationship]) -> nx.DiGraph[str]:
    graph: nx.DiGraph[str] = nx.DiGraph()
    for rel in rels:
        cast(Any, graph).add_edge(rel.pred_ref, rel.succ_ref)
    return graph


def _canonical_cycle(cycle: list[str]) -> tuple[str, ...]:
    if not cycle:
        return ()
    min_idx = min(range(len(cycle)), key=cycle.__getitem__)
    rotated = cycle[min_idx:] + cycle[:min_idx]
    return tuple(rotated)


def find_cycles(rels: Iterable[Relationship]) -> list[tuple[str, ...]]:
    """Return sorted deterministic cycles when the network is not a DAG, else []."""
    graph = build_digraph(rels)
    if nx.is_directed_acyclic_graph(graph):
        return []
    cycles = [_canonical_cycle(list(c)) for c in nx.simple_cycles(graph)]
    return sorted(set(cycles))


def orphan_activities(
    activities: Mapping[str, Activity], rels: Iterable[Relationship]
) -> tuple[list[str], list[str]]:
    """Return `(missing_predecessor_refs, missing_successor_refs)` sorted deterministically."""
    preds: set[str] = set()
    succs: set[str] = set()
    for rel in rels:
        succs.add(rel.succ_ref)
        preds.add(rel.pred_ref)
    missing_pred = sorted(ref for ref in activities if ref not in succs)
    missing_succ = sorted(ref for ref in activities if ref not in preds)
    return missing_pred, missing_succ
