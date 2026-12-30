"""Stable contracts and registry for research specialist agents."""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from collections.abc import Awaitable
from typing import Protocol

from ..bus import ResearchMessage, ResearchMessageBus
from ..agent.orchestrator import AgentResult, ResearchTask
from ..providers import run_with_retry


@dataclass(frozen=True)
class SpecialistDescriptor:
    name: str
    responsibility: str
    capabilities: tuple[str, ...] = ()


class RegisteredSpecialist(Protocol):
    name: str
    responsibility: str

    def run(self, task: ResearchTask) -> AgentResult | Awaitable[AgentResult]: ...


class SpecialistRegistry:
    """Register and invoke specialists without coupling the orchestrator to implementations."""

    def __init__(self) -> None:
        self._agents: dict[str, RegisteredSpecialist] = {}

    def register(self, agent: RegisteredSpecialist) -> None:
        if agent.name in self._agents:
            raise ValueError(f"Specialist '{agent.name}' is already registered")
        self._agents[agent.name] = agent

    def get(self, name: str) -> RegisteredSpecialist:
        try:
            return self._agents[name]
        except KeyError as exc:
            available = ", ".join(self._agents) or "none"
            raise KeyError(f"Specialist '{name}' is not registered. Available: {available}") from exc

    def descriptors(self) -> tuple[SpecialistDescriptor, ...]:
        return tuple(
            SpecialistDescriptor(agent.name, agent.responsibility)
            for agent in self._agents.values()
        )

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._agents)

    def __contains__(self, name: str) -> bool:
        return name in self._agents

    async def run(self, name: str, task: ResearchTask) -> AgentResult:
        agent = self.get(name)
        if inspect.iscoroutinefunction(agent.run):
            return await agent.run(task)
        return await asyncio.to_thread(run_with_retry, lambda: agent.run(task))


async def dispatch_once(bus: ResearchMessageBus, registry: SpecialistRegistry) -> None:
    """Process one queued task and publish a result envelope."""
    message = await bus.consume_inbound()
    if message.message_type != "research.task":
        await bus.publish_outbound(
            ResearchMessage("research.error", {"error": "Unsupported message type"}, message.task_id)
        )
        return
    task = ResearchTask(**message.payload["task"])
    agent_name = message.payload["agent"]
    try:
        result = await registry.run(agent_name, task)
        if result.task_id != task.task_id or result.agent != agent_name:
            raise ValueError("Specialist result does not match the dispatched task")
    except Exception as exc:
        result = AgentResult(task.task_id, agent_name, "failed", error=str(exc))
    await bus.publish_outbound(ResearchMessage("research.result", {"result": result}, task.task_id))


async def dispatch_race_candidate(
    bus: ResearchMessageBus, registry: SpecialistRegistry, agent_name: str, task: ResearchTask
) -> AgentResult:
    """Run one candidate in a collaborative race and publish its result."""
    await bus.publish_inbound(ResearchMessage("research.task.started", {"agent": agent_name}, task.task_id))
    result = await registry.run(agent_name, task)
    await bus.publish_outbound(
        ResearchMessage("research.task.completed", {"agent": agent_name, "result": result}, task.task_id)
    )
    return result


__all__ = ["SpecialistDescriptor", "SpecialistRegistry", "dispatch_once", "dispatch_race_candidate"]
