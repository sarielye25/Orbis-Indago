import asyncio

from research_system.bus import ResearchMessage, ResearchMessageBus
from research_system.orchestration import AgentResult, ResearchTask
from research_system.subagents import SpecialistRegistry, dispatch_once


class FakeSpecialist:
    name = "fake"
    responsibility = "Test specialist"

    def run(self, task):
        return AgentResult(task.task_id, self.name, "completed")


def test_registry_exposes_stable_descriptor_and_rejects_duplicates():
    registry = SpecialistRegistry()
    registry.register(FakeSpecialist())
    assert registry.descriptors()[0].name == "fake"
    try:
        registry.register(FakeSpecialist())
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate specialists should be rejected")


def test_message_bus_dispatches_task_to_registered_specialist():
    async def scenario():
        bus = ResearchMessageBus()
        registry = SpecialistRegistry()
        registry.register(FakeSpecialist())
        task = ResearchTask("task-1", "Test specialist", "subject")
        await bus.publish_inbound(ResearchMessage("research.task", {"agent": "fake", "task": task.__dict__}, task.task_id))
        await dispatch_once(bus, registry)
        result = await bus.consume_outbound()
        assert result.message_type == "research.result"
        assert result.payload["result"].status == "completed"

    asyncio.run(scenario())
