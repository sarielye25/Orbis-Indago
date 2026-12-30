"""Deterministic research orchestration with replaceable specialist agents."""

from __future__ import annotations

import json
import asyncio
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from ..base.models import utc_now
from ..workspace import Workspace


@dataclass(frozen=True)
class ResearchTask:
    task_id: str
    responsibility: str
    query: str
    status: str = "pending"
    target: str = ""


@dataclass(frozen=True)
class EvidenceItem:
    title: str
    url: str
    source_type: str
    summary: str = ""
    task_id: str = ""
    authors: tuple[dict, ...] = ()
    pdf_url: str = ""


@dataclass(frozen=True)
class AgentResult:
    task_id: str
    agent: str
    status: str
    evidence: tuple[EvidenceItem, ...] = ()
    error: str | None = None


@dataclass
class ResearchPlan:
    subject: str
    tasks: list[ResearchTask] = field(default_factory=list)
    status: str = "planned"


class SpecialistAgent(Protocol):
    name: str
    responsibility: str

    def run(self, task: ResearchTask) -> AgentResult: ...


class ArxivAgent:
    """Search arXiv through its public Atom API and return source metadata."""

    name = "arxiv"
    responsibility = "Find relevant research papers on arXiv."

    def __init__(self, max_results: int = 5):
        self.max_results = max_results

    def run(self, task: ResearchTask) -> AgentResult:
        url = "http://export.arxiv.org/api/query?" + urllib.parse.urlencode(
            {"search_query": f"all:{task.query}", "start": 0, "max_results": self.max_results}
        )
        try:
            with urllib.request.urlopen(url, timeout=20) as response:
                body = response.read().decode("utf-8")
            evidence = []
            for entry in body.split("<entry>")[1:]:
                title = _xml_value(entry, "title")
                link = _xml_value(entry, "id")
                summary = " ".join(_xml_value(entry, "summary").split())
                if title and link:
                    evidence.append(EvidenceItem(title, link, "arxiv", summary, task.task_id))
            return AgentResult(task.task_id, self.name, "completed", tuple(evidence))
        except Exception as exc:
            return AgentResult(task.task_id, self.name, "failed", error=str(exc))


class WebAgent:
    """Search the public web and return normalized result metadata."""

    name = "web"
    responsibility = "Find relevant web pages, repositories, and technical discussions."

    def __init__(self, max_results: int = 5):
        self.max_results = max_results

    def run(self, task: ResearchTask) -> AgentResult:
        from ..subagents.tools.search import search_web

        try:
            results = search_web(task.query, self.max_results)
            evidence = tuple(EvidenceItem(item.title, item.url, "web", task_id=task.task_id) for item in results)
            return AgentResult(task.task_id, self.name, "completed", evidence)
        except Exception as exc:
            return AgentResult(task.task_id, self.name, "failed", error=str(exc))


class NatureAgent:
    """Search Nature's public search page without attempting institutional login."""

    name = "nature"
    responsibility = "Find relevant papers and research articles on Nature."

    def __init__(self, max_results: int = 5):
        self.max_results = max_results

    def run(self, task: ResearchTask) -> AgentResult:
        import html
        import re

        url = "https://www.nature.com/search?" + urllib.parse.urlencode({"q": task.query})
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "research-system/0.1"})
            with urllib.request.urlopen(request, timeout=20) as response:
                body = response.read().decode("utf-8", errors="replace")
            matches = re.findall(r'href="(/articles/[^"]+)"[^>]*>(.*?)</a>', body, re.S)
            evidence = []
            seen = set()
            for path, raw_title in matches:
                article_url = "https://www.nature.com" + path
                if article_url in seen:
                    continue
                seen.add(article_url)
                title = re.sub(r"<.*?>", " ", html.unescape(raw_title)).strip()
                evidence.append(EvidenceItem(title or path.rsplit("/", 1)[-1], article_url, "nature", task_id=task.task_id))
                if len(evidence) >= self.max_results:
                    break
            return AgentResult(task.task_id, self.name, "completed", tuple(evidence))
        except Exception as exc:
            return AgentResult(task.task_id, self.name, "failed", error=str(exc))


class ResearchOrchestrator:
    """Create plans, dispatch specialists, and apply bounded context updates."""

    def __init__(self, workspace: Workspace, agents: dict[str, SpecialistAgent]):
        self.workspace = workspace
        self.agents = agents

    @classmethod
    def from_registry(cls, workspace: Workspace, registry) -> "ResearchOrchestrator":
        """Build an orchestrator from a stable specialist registry."""
        return cls(workspace, {name: registry.get(name) for name in registry.names})

    def create_plan(self, subject: str) -> ResearchPlan:
        tasks = [
            ResearchTask(uuid.uuid4().hex[:8], agent.responsibility, subject)
            for agent in self.agents.values()
        ]
        return ResearchPlan(subject.strip(), tasks)

    def execute(self, run_id: str, plan: ResearchPlan) -> list[AgentResult]:
        run = self.workspace.get_run(run_id)
        self._write_plan(run.directory, plan)
        results = []
        for task in plan.tasks:
            agent = self._agent_for(task)
            result = agent.run(task)
            results.append(result)
            task_index = plan.tasks.index(task)
            plan.tasks[task_index] = ResearchTask(task.task_id, task.responsibility, task.query, result.status)
            self._update_context(run.directory, plan, results)
        plan.status = "completed" if all(item.status == "completed" for item in results) else "partial"
        self._write_plan(run.directory, plan)
        return results

    async def execute_via_bus(self, run_id: str, plan: ResearchPlan, registry) -> list[AgentResult]:
        """Dispatch every planned task through the Emerge-style message bus."""
        from ..bus import ResearchMessage, ResearchMessageBus
        from ..subagents import dispatch_once

        run = self.workspace.get_run(run_id)
        bus = ResearchMessageBus()
        results: list[AgentResult] = []
        self._write_plan(run.directory, plan)
        for task in plan.tasks:
            agent_name = next(name for name in registry.names if registry.get(name).responsibility == task.responsibility)
            await bus.publish_inbound(ResearchMessage("research.task", {"agent": agent_name, "task": asdict(task)}, task.task_id))
            await dispatch_once(bus, registry)
            message = await bus.consume_outbound()
            result = message.payload["result"]
            results.append(result)
            index = plan.tasks.index(task)
            plan.tasks[index] = ResearchTask(task.task_id, task.responsibility, task.query, result.status)
            self._update_context(run.directory, plan, results)
        plan.status = "completed" if all(item.status == "completed" for item in results) else "partial"
        self._write_plan(run.directory, plan)
        return results

    async def execute_race(
        self,
        run_id: str,
        task: ResearchTask,
        registry,
        agent_names: tuple[str, ...],
    ) -> AgentResult:
        """Run equivalent specialist searches concurrently and keep the first useful result."""
        from ..bus import ResearchMessage, ResearchMessageBus
        from ..subagents import dispatch_race_candidate

        run = self.workspace.get_run(run_id)
        bus = ResearchMessageBus()
        jobs = [asyncio.create_task(dispatch_race_candidate(bus, registry, name, task)) for name in agent_names]
        winner: AgentResult | None = None
        pending = set(jobs)
        while pending and winner is None:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for job in done:
                result = await job
                if result.status == "completed" and result.evidence:
                    winner = result
                    break
        if winner is None:
            completed = await asyncio.gather(*pending, return_exceptions=True)
            for item in completed:
                if isinstance(item, AgentResult) and item.status == "completed":
                    winner = item
                    break
        for job in pending:
            job.cancel()
        for name in agent_names:
            if winner is not None and name != winner.agent:
                await bus.publish_outbound(ResearchMessage("research.task.cancelled", {"agent": name, "winner": winner.agent}, task.task_id))
        if winner is None:
            winner = AgentResult(task.task_id, "race", "failed", error="No specialist returned usable evidence")
        completed_task = ResearchTask(task.task_id, task.responsibility, task.query, winner.status)
        plan = ResearchPlan(task.query, [completed_task], "completed" if winner.status == "completed" else "partial")
        self._write_plan(run.directory, plan)
        self._update_context(run.directory, plan, [winner])
        bus.write_trace(run.directory / "derived" / "agent-communication.md", "Collaborative agent race")
        return winner

    def _agent_for(self, task: ResearchTask) -> SpecialistAgent:
        for agent in self.agents.values():
            if agent.responsibility == task.responsibility:
                return agent
        raise KeyError(f"No specialist owns task responsibility: {task.responsibility}")

    @staticmethod
    def _write_plan(directory: Path, plan: ResearchPlan) -> None:
        (directory / "memory").mkdir(exist_ok=True)
        (directory / "memory" / "plan.json").write_text(json.dumps(asdict(plan), indent=2) + "\n", encoding="utf-8")

    @staticmethod
    def _update_context(directory: Path, plan: ResearchPlan, results: list[AgentResult]) -> None:
        evidence = []
        for result in results:
            evidence.extend(asdict(item) for item in result.evidence)
        payload = {
            "updated_at": utc_now(),
            "subject": plan.subject,
            "completed_task_ids": [task.task_id for task in plan.tasks if task.status == "completed"],
            "pending_task_ids": [task.task_id for task in plan.tasks if task.status == "pending"],
            "evidence": _deduplicate(evidence),
            "errors": [result.error for result in results if result.error],
        }
        (directory / "memory" / "context.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _xml_value(entry: str, tag: str) -> str:
    start = entry.find(f"<{tag}>")
    if start < 0:
        return ""
    start += len(tag) + 2
    end = entry.find(f"</{tag}>", start)
    return entry[start:end].strip() if end >= 0 else ""


def _deduplicate(items: list[dict]) -> list[dict]:
    seen = set()
    result = []
    for item in items:
        if item["url"] in seen:
            continue
        seen.add(item["url"])
        result.append(item)
    return result
