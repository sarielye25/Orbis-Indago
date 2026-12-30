from __future__ import annotations

import json
import os
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit


CCMIRROR_HOST = "api.claudecodemirror.com"
CCMIRROR_URL = f"https://{CCMIRROR_HOST}/api/openai"


class LanguageModel(Protocol):
    def complete(self, prompt: str) -> str:
        ...


@dataclass
class OpenAICompatibleModel:
    api_key: str = field(repr=False)
    model: str
    base_url: str = "https://api.openai.com/v1/chat/completions"

    def complete(self, prompt: str) -> str:
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
        }).encode("utf-8")
        request = _request(self.base_url, self.api_key, body)
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return payload["choices"][0]["message"]["content"]


@dataclass
class ResponsesModel:
    api_key: str = field(repr=False)
    model: str
    base_url: str

    def complete(self, prompt: str) -> str:
        body = json.dumps({
            "model": self.model,
            "instructions": "Follow the user's request and return the requested output format.",
            "input": [{"role": "user", "content": [{"type": "input_text", "text": prompt}]}],
            "stream": True,
            "store": False,
        }).encode("utf-8")
        request = _request(self.base_url, self.api_key, body)
        request.add_header("Accept", "text/event-stream")
        chunks = []
        with urllib.request.urlopen(request, timeout=120) as response:
            for line in response:
                if not line.startswith(b"data:"):
                    continue
                data = line[5:].strip()
                if not data or data == b"[DONE]":
                    continue
                event = json.loads(data)
                kind = event.get("type")
                if kind == "response.output_text.delta":
                    chunks.append(event["delta"])
                elif kind == "response.completed":
                    if chunks:
                        return "".join(chunks)
                    return "".join(
                        part["text"] for item in event.get("response", {}).get("output", [])
                        for part in item.get("content", []) if part.get("type") == "output_text"
                    )
                elif kind in {"error", "response.failed", "response.incomplete"}:
                    raise RuntimeError(f"Model request ended with {kind}")
        raise RuntimeError("Model stream ended before completion")


def _request(url: str, api_key: str, body: bytes) -> urllib.request.Request:
    return urllib.request.Request(
        url, data=body, method="POST",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )


def _codex_mirror() -> tuple[str, str, str]:
    path = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    try:
        with path.open("rb") as stream:
            config = tomllib.load(stream)
        provider = config.get("model_providers", {}).get(config.get("model_provider"), {})
        base = provider.get("base_url", "")
        url = urlsplit(base)
        if url.scheme == "https" and url.netloc == CCMIRROR_HOST:
            return base, config.get("model") or "gpt-6.1-sol", provider.get("env_key") or "OPENAI_API_KEY"
    except (OSError, ValueError):
        pass
    return CCMIRROR_URL, "gpt-6.1-sol", "OPENAI_API_KEY"


def configured_model() -> LanguageModel | None:
    explicit_base = os.getenv("LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL")
    requested_api = os.getenv("LLM_API", "").strip().lower()
    if requested_api not in {"", "responses", "chat_completions"}:
        raise ValueError("LLM_API must be responses or chat_completions")

    if explicit_base:
        base = explicit_base
    elif requested_api == "chat_completions":
        base = "https://api.openai.com/v1"
    else:
        base, _, _ = _codex_mirror()
    mirror = urlsplit(base).hostname == CCMIRROR_HOST
    if mirror:
        _, default_model, key_name = _codex_mirror()
        api_key = os.getenv("LLM_API_KEY") or os.getenv("CCMIRROR_API_KEY") or os.getenv(key_name)
    else:
        default_model = "gpt-4o-mini"
        api_key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None
    base = base.rstrip("/")
    api = requested_api or (
        "responses" if base.endswith("/responses")
        or (mirror and not base.endswith("/chat/completions")) else "chat_completions"
    )
    suffix = "/responses" if api == "responses" else "/chat/completions"
    for existing in ("/responses", "/chat/completions"):
        if base.endswith(existing):
            base = base.removesuffix(existing)
            break
    adapter = ResponsesModel if api == "responses" else OpenAICompatibleModel
    return adapter(api_key, os.getenv("LLM_MODEL") or default_model, base + suffix)
