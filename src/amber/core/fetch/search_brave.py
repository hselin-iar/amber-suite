from collections.abc import Awaitable, Callable, Mapping
from typing import cast

from .fetch_http import HttpFetch
from .terms import SourcePolicy

BRAVE_HOST = "api.search.brave.com"


def brave_policy(policy: SourcePolicy) -> SourcePolicy:
    return policy.model_copy(update={"storage_allowed": "transient", "benchmark_allowed": False})


async def search_brave(
    http: HttpFetch,
    query: str,
    max_results: int,
    api_key: str,
    sleep: Callable[[float], Awaitable[None]],
) -> list[tuple[str, str]]:
    if max_results <= 0:
        return []
    for attempt in range(3):
        if attempt:
            await sleep(2 ** (attempt - 1))
        response = await http.get(
            f"https://{BRAVE_HOST}/res/v1/web/search",
            "search.query",
            params={"q": query, "count": min(max_results, 20)},
            headers={"X-Subscription-Token": api_key},
        )
        if response.status_code == 200:
            payload = cast("Mapping[str, Mapping[str, list[Mapping[str, str]]]]", response.json())
            rows = payload.get("web", {}).get("results", [])
            return [(row["title"], row["url"]) for row in rows[:max_results]]
        if response.status_code != 429:
            break
    raise RuntimeError("SOURCE_UNAVAILABLE")
