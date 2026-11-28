from .terms import SourcePolicy

BRAVE_HOST = "api.search.brave.com"


def brave_policy(policy: SourcePolicy) -> SourcePolicy:
    return policy.model_copy(update={"storage_allowed": "transient", "benchmark_allowed": False})


async def search_brave(http, query, max_results, api_key, sleep):
    for attempt in range(3):
        response = await http.get(
            f"https://{BRAVE_HOST}/res/v1/web/search", "search",
            params={"q": query, "count": min(max_results, 20)},
            headers={"X-Subscription-Token": api_key},
        )
        if response.status_code != 429:
            break
        if attempt < 2:
            await sleep(2 ** attempt)
    if response.status_code != 200:
        raise RuntimeError("SOURCE_UNAVAILABLE")
    return response.json().get("web", {}).get("results", [])[:max_results]
