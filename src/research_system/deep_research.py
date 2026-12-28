from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import urllib.request
import urllib.error
import time
import uuid
from dataclasses import dataclass


@dataclass(frozen=True)
class DeepResearchSource:
    title: str
    url: str


class OpenDeepResearchAdapter:
    """Adapter for an external Open Deep Research command.

    The command receives the subject as its final argument and must print JSON
    containing either a list of sources or an object with a ``sources`` list.
    """

    def __init__(self, command: str | None = None):
        configured = command or os.getenv("OPEN_DEEP_RESEARCH_COMMAND")
        if not configured:
            raise RuntimeError("Set OPEN_DEEP_RESEARCH_COMMAND before using deep research")
        self.command = shlex.split(configured)

    def search(self, subject: str) -> list[DeepResearchSource]:
        completed = subprocess.run(
            [*self.command, subject],
            check=False,
            capture_output=True,
            text=True,
            timeout=900,
        )
        if completed.returncode:
            raise RuntimeError(completed.stderr.strip() or "Open Deep Research command failed")
        payload = json.loads(completed.stdout)
        if isinstance(payload, dict) and "sources" not in payload and isinstance(payload.get("report"), str):
            urls = sorted(set(re.findall(r"https?://[^\s)\]>]+", payload["report"])))
            return [DeepResearchSource(url, url) for url in urls]
        items = payload.get("sources", payload) if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise ValueError("Open Deep Research output must contain a source list")
        return [DeepResearchSource(item["title"], item["url"]) for item in items]


class LangGraphOpenDeepResearch:
    """Client for a locally running LangGraph Open Deep Research server."""

    def __init__(self, base_url: str | None = None, assistant_id: str | None = None):
        self.base_url = (base_url or os.getenv("OPEN_DEEP_RESEARCH_URL", "http://127.0.0.1:2024")).rstrip("/")
        self.assistant_id = assistant_id or os.getenv("OPEN_DEEP_RESEARCH_ASSISTANT", "Deep Researcher")

    def research(self, subject: str) -> str:
        created = self._request("POST", "/threads", {})
        thread_id = created.get("thread_id") or created.get("id") or uuid.uuid4().hex
        payload = {
            "assistant_id": self.assistant_id,
            "input": {"messages": [{"role": "human", "content": subject}]},
        }
        result = self._request("POST", f"/threads/{thread_id}/runs/wait", payload)
        return self._extract_text(result)

    def health(self) -> tuple[bool, str]:
        try:
            request = urllib.request.Request(self.base_url + "/ok", method="GET")
            with urllib.request.urlopen(request, timeout=5) as response:
                return True, f"Open Deep Research service is available ({response.status})"
        except Exception as exc:
            return False, f"Open Deep Research service unavailable at {self.base_url}: {exc}"

    def _request(self, method: str, path: str, payload: dict) -> dict:
        request = urllib.request.Request(
            self.base_url + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method=method,
        )
        last_error = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=900) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code not in {502, 503, 504} or attempt == 2:
                    raise
                time.sleep(2 ** attempt)
        raise last_error

    @staticmethod
    def _extract_text(payload: object) -> str:
        if isinstance(payload, str):
            return payload
        if isinstance(payload, dict):
            for key in ("final_report", "report", "content", "text"):
                if isinstance(payload.get(key), str):
                    return payload[key]
            for key in ("messages", "values", "output"):
                if key in payload:
                    text = LangGraphOpenDeepResearch._extract_text(payload[key])
                    if text:
                        return text
        if isinstance(payload, list):
            for item in reversed(payload):
                text = LangGraphOpenDeepResearch._extract_text(item)
                if text:
                    return text
        return ""
