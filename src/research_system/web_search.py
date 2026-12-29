"""Provider adapters for discovering public web pages."""

from dataclasses import dataclass
from typing import Protocol

import httpx


@dataclass(frozen=True)
class SearchHit:
    url: str
    text: str


class WebSearch(Protocol):
    async def search(self, query: str, *, domains: tuple[str, ...] = ()) -> list[SearchHit]: ...


class TavilySearch:
    def __init__(self, client: httpx.AsyncClient, api_key: str):
        self.client = client
        self.api_key = api_key

    async def search(self, query: str, *, domains: tuple[str, ...] = ()) -> list[SearchHit]:
        payload = {"query": query, "search_depth": "basic", "max_results": 6}
        if domains:
            payload["include_domains"] = list(domains)
        response = await self.client.post(
            "https://api.tavily.com/search", json=payload,
            headers={"Authorization": f"Bearer {self.api_key}"},
        )
        response.raise_for_status()
        return [SearchHit(row["url"], f"{row.get('title') or ''} {row.get('content') or ''}")
                for row in response.json()["results"] if row.get("url")]
