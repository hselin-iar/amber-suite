"""SearchProvider and FetchProvider adapters, FetchReceipt, WARC snapshots (DOC3-overall §3.1)."""

from amber.core.fetch.gateway import FetchedPage, FetchGateway, FetchRefused, FetchTarget

__all__ = ["FetchGateway", "FetchRefused", "FetchTarget", "FetchedPage"]
