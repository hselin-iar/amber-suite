"""SearchProvider and FetchProvider adapters, FetchReceipt, WARC snapshots (DOC3-overall §3.1)."""

from amber.core.fetch.gateway import FetchedPage, FetchGateway, FetchRefused, FetchTarget
from amber.core.fetch.registry_live import LiveRegistryOutcome, LiveRegistryRecord
from amber.core.fetch.terms import SourcePolicy

__all__ = [
    "FetchGateway",
    "FetchRefused",
    "FetchTarget",
    "FetchedPage",
    "LiveRegistryOutcome",
    "LiveRegistryRecord",
    "SourcePolicy",
]
