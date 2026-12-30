from __future__ import annotations

import html
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str


def search_web(query: str, limit: int = 8) -> list[SearchResult]:
    encoded = urllib.parse.urlencode({"q": query})
    request = urllib.request.Request(
        f"https://html.duckduckgo.com/html/?{encoded}",
        headers={"User-Agent": "research-system/0.1"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        page = response.read().decode("utf-8", errors="replace")
    pattern = re.compile(r'class="result__a" href="//duckduckgo.com/l/\?uddg=([^&]+).*?>(.*?)</a>', re.S)
    results = []
    for encoded_url, raw_title in pattern.findall(page):
        results.append(SearchResult(re.sub(r"<.*?>", "", html.unescape(raw_title)), urllib.parse.unquote(encoded_url)))
        if len(results) >= limit:
            break
    return results
