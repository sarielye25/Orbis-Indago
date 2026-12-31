"""Small registry for named foundation and sub-agent tools."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, object]
    handler: Callable[..., object]

    def schema(self) -> dict[str, object]:
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class ToolRegistry:
    """Register tools by stable name and retrieve them by that name."""

    def __init__(self) -> None:
        self._tools: dict[str, Any] = {}

    def register(self, name: str | ToolSpec, tool: Any = None) -> None:
        if isinstance(name, ToolSpec):
            if tool is not None:
                raise TypeError("A ToolSpec cannot be registered with a second value")
            tool = name
            name = tool.name
        if tool is None:
            raise TypeError("A tool handler or ToolSpec is required")
        if name in self._tools:
            raise ValueError(f"Tool '{name}' is already registered")
        self._tools[name] = tool

    def get(self, name: str) -> Any:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise KeyError(f"Tool '{name}' is not registered") from exc

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._tools)

    def schemas(self) -> list[dict[str, object]]:
        return [tool.schema() for tool in self._tools.values() if isinstance(tool, ToolSpec)]

    def invoke(self, name: str, arguments: dict[str, object]) -> object:
        tool = self.get(name)
        handler = tool.handler if isinstance(tool, ToolSpec) else tool
        return handler(**arguments)
