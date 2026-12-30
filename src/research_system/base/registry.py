"""Small registry for named foundation and sub-agent tools."""

from __future__ import annotations

from typing import Any


class ToolRegistry:
    """Register tools by stable name and retrieve them by that name."""

    def __init__(self) -> None:
        self._tools: dict[str, Any] = {}

    def register(self, name: str, tool: Any) -> None:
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
