from __future__ import annotations

import json
import os
import tomllib
import urllib.request
from dataclasses import dataclass, field
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit


CCMIRROR_HOST = "api.claudecodemirror.com"
CCMIRROR_URL = f"https://{CCMIRROR_HOST}/api/openai/responses"
_API_SUFFIXES = {
    "responses": "/responses",
    "chat_completions": "/chat/completions",
}


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, object]


@dataclass(frozen=True)
class ModelResult:
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()


class ProviderProtocolError(RuntimeError):
    pass


@dataclass(frozen=True)
class ServerSentEvent:
    event: str | None
    data: str


def parse_sse_events(chunks: Iterable[bytes | str]) -> Iterator[ServerSentEvent]:
    buffer = ""
    event_name: str | None = None
    data_lines: list[str] = []

    def dispatch() -> ServerSentEvent | None:
        nonlocal event_name, data_lines
        if not data_lines:
            event_name = None
            return None
        event = ServerSentEvent(event_name, "\n".join(data_lines))
        event_name = None
        data_lines = []
        return event

    for chunk in chunks:
        buffer += chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.removesuffix("\r")
            if not line:
                complete = dispatch()
                if complete is not None:
                    yield complete
                continue
            if line.startswith(":"):
                continue
            field, separator, value = line.partition(":")
            if not separator:
                value = ""
            elif value.startswith(" "):
                value = value[1:]
            if field == "event":
                event_name = value
            elif field == "data":
                if data_lines and _complete_json(data_lines[0]):
                    complete = dispatch()
                    if complete is not None:
                        yield complete
                data_lines.append(value)

    if buffer:
        line = buffer.removesuffix("\r")
        if line and not line.startswith(":"):
            field, separator, value = line.partition(":")
            if separator and value.startswith(" "):
                value = value[1:]
            if field == "event":
                event_name = value
            elif field == "data":
                data_lines.append(value)
    complete = dispatch()
    if complete is not None:
        yield complete


def parse_event_payload(event: ServerSentEvent) -> dict[str, object] | None:
    if not event.data or event.data == "[DONE]":
        return None
    payload = json.loads(event.data)
    if not isinstance(payload, dict):
        raise ValueError("SSE event payload must be a JSON object")
    return payload


def _complete_json(value: str) -> bool:
    if value == "[DONE]":
        return True
    try:
        json.loads(value)
    except json.JSONDecodeError:
        return False
    return True


class LanguageModel(Protocol):
    def complete(self, prompt: str) -> str:
        ...

    def complete_result(self, prompt: str, tools: list[dict[str, object]] | None = None) -> ModelResult:
        ...


@dataclass
class OpenAICompatibleModel:
    api_key: str = field(repr=False)
    model: str
    base_url: str = "https://api.openai.com/v1/chat/completions"

    def complete(self, prompt: str) -> str:
        return self.complete_result(prompt).text

    def complete_result(self, prompt: str, tools: list[dict[str, object]] | None = None) -> ModelResult:
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            **({"tools": tools} if tools else {}),
        }).encode("utf-8")
        request = _request(self.base_url, self.api_key, body)
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return _parse_chat_completion(payload)


def _parse_chat_completion(payload: object) -> ModelResult:
    if not isinstance(payload, dict):
        raise ProviderProtocolError("Chat Completions payload must be an object")
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ProviderProtocolError("Chat Completions payload must contain a non-empty choices list")
    choice = choices[0]
    if not isinstance(choice, dict):
        raise ProviderProtocolError("Chat Completions choice must be an object")
    message = choice.get("message")
    if not isinstance(message, dict):
        raise ProviderProtocolError("Chat Completions choice must contain a message object")

    content = message.get("content", "")
    if content is not None and not isinstance(content, str):
        raise ProviderProtocolError("Chat Completions message content must be a string or null")

    raw_calls = message.get("tool_calls", [])
    if not isinstance(raw_calls, list):
        raise ProviderProtocolError("Chat Completions tool_calls must be a list")
    calls: list[ToolCall] = []
    for raw_call in raw_calls:
        if not isinstance(raw_call, dict):
            raise ProviderProtocolError("Chat Completions tool call must be an object")
        call_id = raw_call.get("id")
        function = raw_call.get("function")
        if not isinstance(call_id, str) or not call_id:
            raise ProviderProtocolError("Chat Completions tool call must contain a non-empty id")
        if not isinstance(function, dict):
            raise ProviderProtocolError("Chat Completions tool call must contain a function object")
        name = function.get("name")
        arguments_text = function.get("arguments")
        if not isinstance(name, str) or not name:
            raise ProviderProtocolError("Chat Completions tool function must contain a non-empty name")
        if not isinstance(arguments_text, str):
            raise ProviderProtocolError("Chat Completions tool arguments must be a JSON string")
        try:
            arguments = json.loads(arguments_text)
        except json.JSONDecodeError as exc:
            raise ProviderProtocolError("Chat Completions tool arguments contain invalid JSON") from exc
        if not isinstance(arguments, dict):
            raise ProviderProtocolError("Chat Completions tool arguments must decode to an object")
        calls.append(ToolCall(call_id, name, arguments))
    return ModelResult(content or "", tuple(calls))


@dataclass
class ResponsesModel:
    api_key: str = field(repr=False)
    model: str
    base_url: str

    def complete(self, prompt: str) -> str:
        return self.complete_result(prompt).text

    def complete_result(self, prompt: str, tools: list[dict[str, object]] | None = None) -> ModelResult:
        body = json.dumps({
            "model": self.model,
            "instructions": "Follow the user's request and return the requested output format.",
            "input": [{"role": "user", "content": [{"type": "input_text", "text": prompt}]}],
            **({"tools": tools} if tools else {}),
            "stream": True,
            "store": False,
        }).encode("utf-8")
        request = _request(self.base_url, self.api_key, body)
        request.add_header("Accept", "text/event-stream")
        chunks: list[str] = []
        calls: dict[str, dict[str, object]] = {}
        with urllib.request.urlopen(request, timeout=120) as response:
            for sse_event in parse_sse_events(response):
                event = parse_event_payload(sse_event)
                if event is None:
                    continue
                kind = event.get("type")
                if kind == "response.output_text.delta":
                    chunks.append(event["delta"])
                elif kind == "response.output_item.added":
                    item = event.get("item", {})
                    if item.get("type") in {"function_call", "custom_tool_call"}:
                        call_id = item.get("call_id") or item.get("id") or event.get("item_id")
                        if call_id:
                            calls[str(call_id)] = {
                                "name": item.get("name", ""),
                                "argument_chunks": [],
                            }
                elif kind in {"response.function_call_arguments.delta", "response.custom_tool_call_input.delta"}:
                    call_id = event.get("item_id") or event.get("call_id")
                    if call_id in calls:
                        calls[call_id]["argument_chunks"].append(event.get("delta", ""))
                elif kind in {"response.function_call_arguments.done", "response.custom_tool_call_input.done"}:
                    call_id = event.get("item_id") or event.get("call_id")
                    if call_id in calls:
                        calls[call_id]["arguments"] = event.get("arguments", event.get("input", "{}"))
                elif kind == "response.completed":
                    text = "".join(chunks) or "".join(
                        part["text"] for item in event.get("response", {}).get("output", [])
                        for part in item.get("content", []) if part.get("type") == "output_text"
                    )
                    result_calls = []
                    for call_id, call in calls.items():
                        raw = call.get("arguments", "".join(call["argument_chunks"])) or "{}"
                        result_calls.append(ToolCall(call_id, str(call["name"]), json.loads(raw)))
                    return ModelResult(text, tuple(result_calls))
                elif kind in {"error", "response.failed", "response.incomplete"}:
                    raise RuntimeError(f"Model request ended with {kind}: {event}")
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
            base = base.rstrip("/")
            if base.endswith("/chat/completions"):
                base = base.removesuffix("/chat/completions")
            if not base.endswith("/responses"):
                base += "/responses"
            return base, config.get("model") or "gpt-6.1-sol", provider.get("env_key") or "OPENAI_API_KEY"
    except (OSError, ValueError):
        pass
    return CCMIRROR_URL, "gpt-6.1-sol", "OPENAI_API_KEY"


def _select_api_url(base_url: str, requested_api: str) -> tuple[str, str]:
    """Validate API selection and return one normalized endpoint suffix."""
    base = base_url.rstrip("/")
    found: list[str] = []
    while True:
        match = next((api for api, suffix in _API_SUFFIXES.items() if base.endswith(suffix)), None)
        if match is None:
            break
        found.append(match)
        base = base[: -len(_API_SUFFIXES[match])].rstrip("/")

    if len(set(found)) > 1:
        raise ValueError("LLM_BASE_URL contains conflicting API suffixes")
    url_api = found[0] if found else ""
    if requested_api and url_api and requested_api != url_api:
        raise ValueError(
            f"LLM_API={requested_api!r} conflicts with the URL suffix for {url_api!r}"
        )
    api = requested_api or url_api
    if not api:
        raise ValueError(
            "LLM_API must be set when LLM_BASE_URL has no /responses or "
            "/chat/completions suffix"
        )
    return base + _API_SUFFIXES[api], api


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
    base, api = _select_api_url(base, requested_api)
    adapter = ResponsesModel if api == "responses" else OpenAICompatibleModel
    return adapter(api_key, os.getenv("LLM_MODEL") or default_model, base)
