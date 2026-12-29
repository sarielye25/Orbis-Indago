import json
import time

from research_system.orchestration import AgentResult, EvidenceItem, ResearchOrchestrator, NatureAgent, WebAgent
from research_system.workspace import Workspace
from research_system.subagents import SpecialistRegistry


class FakeAgent:
    name = "fake"
    responsibility = "Test a bounded specialist."

    def run(self, task):
        return AgentResult(task.task_id, self.name, "completed", (EvidenceItem("Example", "https://example.com", "test", task_id=task.task_id),))


def test_orchestrator_persists_plan_and_deduplicated_context(tmp_path):
    workspace = Workspace(tmp_path)
    run = workspace.create_run("world models")
    orchestrator = ResearchOrchestrator(workspace, {"fake": FakeAgent()})
    plan = orchestrator.create_plan(run.subject)
    results = orchestrator.execute(run.run_id, plan)
    assert results[0].status == "completed"
    saved_plan = json.loads((run.directory / "memory" / "plan.json").read_text())
    context = json.loads((run.directory / "memory" / "context.json").read_text())
    assert saved_plan["status"] == "completed"
    assert len(context["evidence"]) == 1
    assert context["completed_task_ids"] == [plan.tasks[0].task_id]


def test_arxiv_agent_is_a_replaceable_specialist(monkeypatch):
    from research_system.orchestration import ArxivAgent, ResearchTask

    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return b"<entry><title>Paper</title><id>https://arxiv.org/abs/1</id><summary>Abstract</summary></entry>"

    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: Response())
    result = ArxivAgent().run(ResearchTask("1", "Find papers", "robot learning"))
    assert result.status == "completed"
    assert result.evidence[0].source_type == "arxiv"


def test_orchestrator_can_execute_through_registry_and_bus(tmp_path):
    workspace = Workspace(tmp_path)
    run = workspace.create_run("world models")
    registry = SpecialistRegistry()
    registry.register(FakeAgent())
    orchestrator = ResearchOrchestrator.from_registry(workspace, registry)
    plan = orchestrator.create_plan(run.subject)
    import asyncio
    results = asyncio.run(orchestrator.execute_via_bus(run.run_id, plan, registry))
    assert results[0].status == "completed"


def test_race_keeps_fastest_agent_and_writes_communication_trace(tmp_path):
    class SlowAgent(FakeAgent):
        name = "slow"
        def run(self, task):
            time.sleep(0.05)
            return super().run(task)

    class FastAgent(FakeAgent):
        name = "fast"

    workspace = Workspace(tmp_path)
    run = workspace.create_run("Dreamer V3")
    registry = SpecialistRegistry()
    registry.register(SlowAgent())
    registry.register(FastAgent())
    orchestrator = ResearchOrchestrator.from_registry(workspace, registry)
    task = __import__("research_system.orchestration", fromlist=["ResearchTask"]).ResearchTask("race", "Test specialist", "Dreamer V3")
    import asyncio
    winner = asyncio.run(orchestrator.execute_race(run.run_id, task, registry, ("slow", "fast")))
    assert winner.agent == "fast"
    trace = (run.directory / "derived" / "agent-communication.md").read_text()
    assert "research.task.started" in trace
    assert "research.task.completed" in trace
    assert "research.task.cancelled" in trace


def test_nature_agent_parses_public_article_links(monkeypatch):
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return b'<a href="/articles/abc">Dreamer V3 paper</a>'

    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: Response())
    result = NatureAgent().run(__import__("research_system.orchestration", fromlist=["ResearchTask"]).ResearchTask("1", "Find relevant papers and research articles on Nature.", "Dreamer V3"))
    assert result.evidence[0].url == "https://www.nature.com/articles/abc"
