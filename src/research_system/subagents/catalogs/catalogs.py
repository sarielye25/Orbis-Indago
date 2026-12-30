"""Cancellable public research catalog searches."""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import replace
from xml.etree import ElementTree

import httpx

from ...agent.orchestrator import AgentResult, EvidenceItem, ResearchTask

ARXIV_REQUEST_INTERVAL = 3.0


def normalized(text: str) -> str:
    return "".join(re.findall(r"\w+", text.casefold()))


class CatalogSpecialist:
    def __init__(self, name: str, client: httpx.AsyncClient, limit: int, refine=None):
        self.name = name
        self.client = client
        self.limit = limit
        self.pages_read = 0
        self.refine = refine
        self._last_arxiv_request: float | None = None
        self._arxiv_lock = asyncio.Lock()
        self.responsibility = {
            "arxiv": "Find preprints and abstracts",
            "nature": "Find Nature Portfolio journal metadata through Crossref",
            "github": "Find public GitHub repositories and descriptions",
            "openalex": "Find related scholarly works across publishers",
        }[name]

    async def run(self, task: ResearchTask) -> AgentResult:
        async with asyncio.timeout(22):
            try:
                evidence = await self.search(task)
            except (httpx.TimeoutException, httpx.ConnectError):
                evidence = await self.search(task)
        if self.refine and not task.target and len(evidence) < min(2, self.limit):
            try:
                async with asyncio.timeout(12):
                    query = await self.refine(self.name, task, evidence)
                    if query and query.casefold() != task.query.casefold():
                        extra = await self.search(replace(task, query=query))
                        evidence = list({item.url: item for item in evidence + extra}.values())[:self.limit]
            except (TimeoutError, httpx.HTTPError, ValueError):
                pass
        return AgentResult(task.task_id, self.name, "completed", tuple(evidence))

    async def get(self, url: str, *, headers: dict[str, str] | None = None, **params) -> httpx.Response:
        if self.name == "arxiv":
            async with self._arxiv_lock:
                loop = asyncio.get_running_loop()
                if self._last_arxiv_request is not None:
                    await asyncio.sleep(max(0, ARXIV_REQUEST_INTERVAL - (loop.time() - self._last_arxiv_request)))
                self._last_arxiv_request = loop.time()
                response = await self.client.get(url, params=params, headers=headers)
        else:
            response = await self.client.get(url, params=params, headers=headers)
        response.raise_for_status()
        self.pages_read += 1
        return response

    async def search(self, task: ResearchTask) -> list[EvidenceItem]:
        query = task.query.replace('"', "")
        terms = normalized(query)
        metadata = {}
        if self.name == "arxiv":
            expression = (
                " OR ".join(f'ti:"{title}"' for title in task.target.split("|"))
                if task.target else f'abs:"{query}"'
            )
            if not task.target and terms != query.casefold():
                expression += f' OR abs:"{terms}" OR ti:"{terms}"'
            response = await self.get(
                "https://export.arxiv.org/api/query",
                search_query=expression, max_results=self.limit,
            )
            root = ElementTree.fromstring(response.content)
            if not root.tag.endswith("}feed"):
                raise ValueError("Unexpected arXiv response")
            rows = [
                (node.findtext("{*}title"), node.findtext("{*}id"), node.findtext("{*}summary"))
                for node in root.findall("{*}entry")
            ]
            for node in root.findall("{*}entry"):
                author_nodes = node.findall("{*}author")
                authors = tuple({"name": author.findtext("{*}name", ""),
                                 "position": "first" if index == 0 else "last" if index == len(author_nodes) - 1 else "middle",
                                 "affiliations": [a.text for a in author.findall("{*}affiliation") if a.text]}
                                for index, author in enumerate(author_nodes))
                pdf = next((link.get("href", "") for link in node.findall("{*}link")
                            if link.get("title") == "pdf"), "")
                metadata[node.findtext("{*}id")] = (authors, pdf)
        elif self.name == "nature":
            response = await self.get(
                "https://api.crossref.org/works",
                **{"query.title": query, "filter": "prefix:10.1038", "rows": self.limit},
            )
            rows = [
                ((item.get("title") or [""])[0], item.get("URL"), item.get("abstract"))
                for item in response.json()["message"]["items"]
            ]
        elif self.name == "openalex":
            filters = {"filter": "type:article,primary_location.source.type:journal"} if task.task_id == "journals" else {}
            api_key = os.environ.get("OPENALEX_API_KEY", "").strip()
            headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
            response = await self.get(
                "https://api.openalex.org/works", headers=headers,
                search=query, **{"per-page": self.limit}, **filters,
            )
            rows = []
            for item in response.json()["results"]:
                positions = item.get("abstract_inverted_index") or {}
                abstract = " ".join(word for _, word in sorted(
                    (position, word) for word, indexes in positions.items() for position in indexes
                ))
                rows.append((item.get("display_name"), item.get("doi") or item.get("id"), abstract))
                authors = tuple({"name": (a.get("author") or {}).get("display_name", ""),
                                 "id": (a.get("author") or {}).get("id"),
                                 "orcid": (a.get("author") or {}).get("orcid"),
                                 "position": a.get("author_position"),
                                 "corresponding": a.get("is_corresponding", False),
                                 "affiliations": [i["display_name"] for i in a.get("institutions", [])
                                                  if i.get("display_name")]}
                                for a in item.get("authorships", []))
                locations = [item.get("best_oa_location"), *(item.get("locations") or [])]
                pdf = next((loc["pdf_url"] for loc in locations
                            if loc and loc.get("is_oa") and loc.get("pdf_url")), "")
                metadata[item.get("doi") or item.get("id")] = (authors, pdf)
        else:
            github_query = terms if re.fullmatch(r"\w+[\s-]+v\d+", query, re.I) else query
            response = await self.get(
                "https://api.github.com/search/repositories", q=github_query, per_page=self.limit
            )
            rows = [
                (item.get("full_name"), item.get("html_url"), item.get("description"))
                for item in response.json()["items"]
            ]
        return [
            EvidenceItem(
                " ".join(title.split())[:400], url.replace("http://arxiv.org/", "https://arxiv.org/"),
                self.name, " ".join(re.sub(r"<[^>]+>", " ", summary or "").split())[:4000],
                task.task_id, *metadata.get(url, ((), "")),
            )
            for title, url, summary in rows if title and url
        ]
