from __future__ import annotations

import re
import urllib.parse
import urllib.request
import json
import shutil
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str


def search_web(query: str, limit: int = 8) -> list[SearchResult]:
    ego = shutil.which("ego-browser")
    if ego:
        script = r'''
const input = INPUT_CONFIG;
const task = await createTaskSpace("Orbis web search " + Math.random().toString(16).slice(2));
const page = task.page("p1");
const results = [];
try {
  await page.goto("https://www.google.com/search?q=" + encodeURIComponent(input.query), { timeout: 15000 });
  const rows = await page.evaluate(() => Array.from(document.querySelectorAll("a"), a => ({
    url: a.href, title: (a.innerText || "").trim(),
  })).filter(row => /^https?:\/\//.test(row.url) && row.title));
  const seen = new Set();
  for (const row of rows) {
    if (seen.has(row.url) || /google\.com$|accounts\.google\.com$/.test(new URL(row.url).hostname)) continue;
    seen.add(row.url); results.push(row);
    if (results.length >= input.limit) break;
  }
} finally { await task.finish({ keep: [] }); }
console.log("ORBIS_WEB_RESULTS " + JSON.stringify(results));
'''
        config = json.dumps({"query": query, "limit": limit})
        completed = subprocess.run([ego, "nodejs"], input=script.replace("INPUT_CONFIG", config).encode("utf-8"),
                                   capture_output=True, timeout=45)
        stdout = completed.stdout.decode("utf-8", errors="replace")
        marker = next((line for line in stdout.splitlines() if line.startswith("ORBIS_WEB_RESULTS ")), None)
        if completed.returncode == 0 and marker:
            rows = json.loads(marker.removeprefix("ORBIS_WEB_RESULTS "))
            return [SearchResult(row["title"], row["url"]) for row in rows]
    raise RuntimeError("Ego Lite is required for web search")
