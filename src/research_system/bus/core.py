"""Async message transport for decoupled research orchestration."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from pathlib import Path


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ResearchMessage:
    """A message sent to or from a research specialist."""

    message_type: str
    payload: dict[str, Any]
    task_id: str
    created_at: str = field(default_factory=_utc_now)

    def __post_init__(self) -> None:
        if not self.message_type.strip():
            raise ValueError("message_type must not be empty")
        if not self.task_id.strip():
            raise ValueError("task_id must not be empty")
        if not isinstance(self.payload, dict):
            raise TypeError("payload must be a dictionary")


class ResearchMessageBus:
    """Decouple orchestration from specialist execution."""

    def __init__(self, *, trace: bool = True) -> None:
        self.inbound: asyncio.Queue[ResearchMessage] = asyncio.Queue()
        self.outbound: asyncio.Queue[ResearchMessage] = asyncio.Queue()
        self.trace: list[ResearchMessage] = []
        self.trace_enabled = trace

    def record(self, message: ResearchMessage) -> None:
        if self.trace_enabled:
            self.trace.append(message)

    async def publish_inbound(self, message: ResearchMessage) -> None:
        self.record(message)
        await self.inbound.put(message)

    async def consume_inbound(self) -> ResearchMessage:
        return await self.inbound.get()

    async def publish_outbound(self, message: ResearchMessage) -> None:
        self.record(message)
        await self.outbound.put(message)

    def write_trace(self, path: Path, title: str = "Research agent communication trace", *, append: bool = False) -> None:
        """Write a human-readable trace for debugging collaborative workflows."""
        lines = [f"# {title}", "", "| Time | Type | Task | Payload |", "|---|---|---|---|"]
        for message in self.trace:
            payload = str(message.payload).replace("|", "\\|").replace("\n", " ")
            lines.append(f"| {message.created_at} | {message.message_type} | {message.task_id} | {payload} |")
        with path.open("a" if append else "w", encoding="utf-8") as output:
            output.write("\n".join(lines) + "\n\n")

    async def consume_outbound(self) -> ResearchMessage:
        return await self.outbound.get()


__all__ = ["ResearchMessage", "ResearchMessageBus"]
