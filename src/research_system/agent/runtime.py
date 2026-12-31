"""A bounded model-to-tool loop shared by interactive agent modes."""

from __future__ import annotations

import json

from ..base.registry import ToolRegistry
from ..providers.models import LanguageModel, ModelResult


class AgentRuntime:
    def __init__(self, model: LanguageModel, tools: ToolRegistry, instructions: str, max_rounds: int = 4):
        self.model = model
        self.tools = tools
        self.instructions = instructions
        self.max_rounds = max_rounds

    def respond(self, prompt: str, context: list[dict[str, object]] | None = None) -> ModelResult:
        messages = list(context or [])
        messages.append({"role": "user", "content": prompt})
        for _ in range(self.max_rounds):
            request = self.instructions + "\nConversation:\n" + json.dumps(messages, ensure_ascii=False)
            result = self.model.complete_result(request, self.tools.schemas())
            if not result.tool_calls:
                return result
            for call in result.tool_calls:
                tool_result = self.tools.invoke(call.name, call.arguments)
                messages.append({"role": "assistant", "tool_call_id": call.call_id,
                                 "name": call.name, "arguments": call.arguments})
                messages.append({"role": "tool", "tool_call_id": call.call_id,
                                 "content": json.dumps(tool_result, ensure_ascii=False, default=str)})
        raise RuntimeError("Agent exceeded its tool-call round limit")
