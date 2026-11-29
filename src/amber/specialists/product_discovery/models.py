"""Run-local evidence state for product discovery."""

from dataclasses import dataclass, field

from amber.core.contract import ErrorItem, Finding, OpenItem
from amber.core.contract.tasks.product_discovery import (
    CompareCandidatesTask,
    FindAlternativesTask,
    ResolveProductTask,
)

from .domain.cells import Requirement
from .verify.gates import GateReport


@dataclass
class RunState:
    task: FindAlternativesTask | CompareCandidatesTask | ResolveProductTask
    requirements: dict[str, Requirement] = field(default_factory=dict[str, Requirement])
    verification_reports: dict[str, GateReport] = field(default_factory=dict[str, GateReport])
    findings: list[Finding] = field(default_factory=list[Finding])
    open_items: list[OpenItem] = field(default_factory=list[OpenItem])
    blocked: ErrorItem | None = None
