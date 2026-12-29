"""Bounded, isolated context construction for specialist tasks."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from .orchestration import ResearchTask


@dataclass
class SpecialistContext:
    task: ResearchTask
    messages: list[dict[str, Any]]


class SpecialistContextBuilder:
    """Build a fresh context for each task without sharing agent histories."""

    def __init__(self, agent_name: str, system_prompt: str, max_context_chars: int = 12000):
        if max_context_chars < 100:
            raise ValueError("max_context_chars must be at least 100")
        self.agent_name = agent_name
        self.system_prompt = system_prompt.strip()
        self.max_context_chars = max_context_chars

    def build(self, task: ResearchTask, shared_context: dict[str, Any] | None = None) -> SpecialistContext:
        payload = json.dumps(shared_context or {}, ensure_ascii=False, indent=2)
        payload = payload[: self.max_context_chars]
        return SpecialistContext(
            task,
            [
                {"role": "system", "content": f"# {self.agent_name}\n\n{self.system_prompt}"},
                {
                    "role": "user",
                    "content": f"# Task\n\nResponsibility: {task.responsibility}\nQuery: {task.query}\n\n# Shared Context\n\n{payload}",
                },
            ],
        )
