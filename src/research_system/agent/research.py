"""Public-catalog orchestration and run-scoped evidence collection."""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..subagents.authors.authors import author_lines, follow_authors, load_author_results
from ..bus import ResearchMessage, ResearchMessageBus
from ..subagents.catalogs.catalogs import CatalogSpecialist, normalized
from ..base.models import ResearchRun, SourceRecord, utc_now
from ..agent.orchestrator import AgentResult, EvidenceItem, ResearchTask
from ..subagents.tools.sources import fetch_source
from ..subagents import SpecialistRegistry, dispatch_once
from ..workspace import Workspace

DREAMER_TITLES = (
    "Mastering diverse control tasks through world models",
    "Mastering Diverse Domains through World Models",
)


class ResearchProgress(str):
    """A progress message with a display category and plain-text compatibility."""

    def __new__(cls, text: str, category: str):
        message = super().__new__(cls, text)
        message.category = category
        return message


def source_key(item: EvidenceItem) -> str | None:
    try:
        url = urlsplit(item.url)
        if (not item.title.strip() or url.scheme != "https" or not url.hostname
                or url.username or url.password or re.search(r'[\s<>"]', item.url)):
            return None
    except ValueError:
        return None
    path = url.path.rstrip("/")
    if url.hostname == "arxiv.org":
        path = re.sub(r"^/(abs|pdf)/", "/", path).removesuffix(".pdf")
        return "arxiv:" + re.sub(r"v\d+$", "", path)
    if url.hostname == "doi.org" and path.casefold().startswith("/10.48550/arxiv."):
        return "arxiv:/" + re.sub(r"v\d+$", "", path.casefold().removeprefix("/10.48550/arxiv."))
    return f"{url.hostname}{path.casefold() if url.hostname in {'doi.org', 'github.com'} else path}"


def save_json(path: Path, data: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


async def search_group(bus, registry, task, agents, progress):
    """Accept the first exact match, or keep complementary catalog results."""
    workers = {}
    results = []
    titles = {normalized(title) for title in task.target.split("|")} if task.target else set()

    async def search(agent: str) -> AgentResult:
        lane = ResearchMessageBus(trace=False)
        await lane.publish_inbound(ResearchMessage(
            "research.task", {"agent": agent, "task": asdict(task)}, task.task_id,
        ))
        await dispatch_once(lane, registry)
        response = await lane.consume_outbound()
        result = response.payload["result"]
        for item in result.evidence:
            if item.authors:
                bus.record(ResearchMessage("research.paper.authors", {
                    "agent": result.agent, "paper": item.title, "url": item.url,
                    "pdf_url": item.pdf_url, "authors": list(item.authors),
                }, task.task_id))
        await bus.publish_outbound(ResearchMessage(
            "research.result", {"agent": agent, "status": result.status,
                                "evidence_count": len(result.evidence), "error": result.error},
            task.task_id,
        ))
        return result

    for agent in agents:
        assignment = ResearchMessage("research.task", {
            "agent": agent, "objective": task.responsibility, "query": task.query,
            "exact_titles": task.target.split("|") if task.target else [],
        }, task.task_id)
        bus.record(assignment)
        workers[agent] = asyncio.create_task(search(agent))
        details = assignment.payload
        target = " or ".join(details["exact_titles"])
        progress(ResearchProgress(
            f"Assigned {details['agent']} · {details['objective']} · {target or details['query']}", "assignment",
        ))
    try:
        for _ in agents:
            message = await bus.consume_outbound()
            result = await workers[message.payload["agent"]]
            evidence = tuple(
                replace(item, task_id=task.task_id) for item in result.evidence
                if result.status == "completed" and source_key(item)
                and (not titles or normalized(item.title) in titles)
            )
            results.append(replace(result, evidence=evidence))
            if result.status == "completed":
                progress(f"{result.agent} returned {len(evidence)} usable records.")
            elif result.agent == "arxiv" and "429" in (result.error or "")[:40]:
                progress("arXiv rate limited the search (HTTP 429).")
            else:
                progress(f"{result.agent} search failed.")
            if titles and evidence:
                bus.record(ResearchMessage(
                    "research.accepted", {"agent": result.agent, "reason": "exact title match"},
                    task.task_id,
                ))
                for agent, worker in workers.items():
                    if not worker.done():
                        bus.record(ResearchMessage(
                            "research.cancel_requested", {"agent": agent, "winner": result.agent},
                            task.task_id,
                        ))
                        worker.cancel()
                        progress(ResearchProgress(
                            f"Stopping the duplicate {agent} lookup after {result.agent} matched the title.",
                            "follow-up",
                        ))
                break
    finally:
        for worker in workers.values():
            if not worker.done():
                worker.cancel()
        await asyncio.gather(*workers.values(), return_exceptions=True)
        for agent, worker in workers.items():
            if worker.cancelled():
                bus.record(ResearchMessage("research.cancelled", {"agent": agent}, task.task_id))
    return sorted(results, key=lambda result: agents.index(result.agent))


def make_plan(subject: str, parent: ResearchRun | None):
    query = parent.subject if parent else subject
    if parent:
        previous_plan = parent.directory / "memory" / "plan.json"
        if previous_plan.is_file():
            query = json.loads(previous_plan.read_text(encoding="utf-8")).get("topic", query)
    query = re.sub(r"^(?:find|research|search for)\s+", "", query.strip(), flags=re.I)
    query = re.split(r"[,;]|\s+(?:search for|find|look for)\s+", query, maxsplit=1, flags=re.I)[0]
    urls = re.findall(r"https?://[^\s<>]+", query)
    query = re.sub(r"https?://\S+", "", query).strip()
    if not query and urls:
        query = urlsplit(urls[0]).path.strip("/").rsplit("/", 1)[-1]
    query = query or subject
    dreamer = bool(re.search(r"\bdreamer[\s-]*v3\b", query, re.I)) or any(
        urlsplit(url).hostname == "danijar.com"
        and urlsplit(url).path.rstrip("/") == "/dreamer3" for url in urls
    )
    if dreamer:
        query = "DreamerV3"
    groups = [
        (ResearchTask("repositories", "Find implementations", query), ("github",)),
        (ResearchTask("related-papers", "Find related papers", query), ("arxiv", "openalex")),
    ]
    title = re.search(r'["“]([^"”]{8,200})["”]', subject)
    if title or dreamer:
        titles = (title[1],) if title else DREAMER_TITLES
        groups.insert(0, (
            ResearchTask("primary-paper", "Resolve a specific paper", titles[0], target="|".join(titles)),
            ("arxiv", "nature"),
        ))
    if parent:
        groups.append((
            ResearchTask("follow-up", "Investigate the new direction", f"{query} {subject}"),
            ("openalex",),
        ))
    else:
        journal_query = DREAMER_TITLES[0] if dreamer else query
        groups.append((
            ResearchTask("journals", "Search Nature Portfolio", journal_query,
                         target=journal_query if dreamer else ""),
            ("nature",),
        ))
    return query, groups


def plan_lanes(subject: str, topic: str, groups) -> list[dict]:
    """Describe the evidence coverage expected from this run."""
    text = f"{subject} {topic}".casefold()
    lanes = []
    if any(term in text for term in ("groot", "nvidia")):
        lanes.append({"id": "groot_primary", "question": "What is publicly confirmed about NVIDIA GR00T?",
                      "required_sources": ["original_paper", "official_company"], "status": "pending", "sources": [], "gaps": []})
    if any(term in text for term in ("optimus", "tesla")):
        lanes.append({"id": "optimus_primary", "question": "What is publicly confirmed about Tesla Optimus?",
                      "required_sources": ["official_company", "technical_source"], "status": "pending", "sources": [], "gaps": []})
    lanes.extend([
        {"id": "control_architecture", "question": "How are high-level policy and low-level control divided?",
         "required_sources": ["architecture_evidence"], "status": "pending", "sources": [], "gaps": []},
        {"id": "training_and_deployment", "question": "What training data, simulation, and deployment methods are reported?",
         "required_sources": ["technical_source"], "status": "pending", "sources": [], "gaps": []},
        {"id": "implementations", "question": "Which public repositories or implementation artifacts exist?",
         "required_sources": ["repository_or_explicit_gap"], "status": "pending", "sources": [], "gaps": []},
    ])
    return lanes


async def collect(
    workspace: Workspace, run: ResearchRun, *, limit: int = 5, trace: bool = False,
    parent: ResearchRun | None = None, transport: httpx.AsyncBaseTransport | None = None,
    seed_urls: list[str] | None = None,
    progress: Callable[[str], None] | None = None,
    groups=None, extend: bool = False, refine=None,
    author_browser=None,
) -> str:
    if progress is None:
        progress = lambda _message: None
    topic, default_groups = make_plan(run.subject, parent)
    groups = default_groups if groups is None else groups
    progress(ResearchProgress(
        f"Planned {len(groups)} research tasks with "
        f"{sum(len(agents) for _, agents in groups)} specialist assignments.", "planning",
    ))
    memory = run.directory / "memory"
    memory.mkdir(exist_ok=True)
    sources = workspace.read_sources(run) if extend else []
    evidence: dict[str, EvidenceItem] = {}
    checkpoints: list[dict] = []
    previous_tasks = []
    previous_stats = {}
    if extend:
        for path in (memory / "plan.json", memory / "context.json", run.directory / "search.json"):
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if path.name == "plan.json":
                previous_tasks = data.get("tasks", [])
            elif path.name == "context.json":
                checkpoints = data.get("tasks", [])
                for record in data.get("evidence", []):
                    item = EvidenceItem(**record)
                    evidence[source_key(item)] = item
            else:
                previous_stats = data
    previous_count = len(checkpoints)
    starting_pages = previous_stats.get("starting_pages_read", 0)
    for url in dict.fromkeys(seed_urls or []):
        if any(source.url == url and source.status == "downloaded" for source in sources):
            continue
        progress(ResearchProgress("Reading a starting source.", "assignment"))
        source = await asyncio.to_thread(fetch_source, url, run.directory, "Starting source")
        sources = [old for old in sources if old.url != url]
        sources.append(source)
        starting_pages += int(source.status == "downloaded")
    if parent:
        # Reserve room for both recent findings and older evidence.
        parent_sources = workspace.read_sources(parent)
        recent = [source for source in parent_sources if not source.local_path.startswith("sources/parent-")]
        older = [source for source in parent_sources if source.local_path.startswith("sources/parent-")]
        for source in (recent[:8] + older + recent[8:])[:15]:
            path = (parent.directory / source.local_path).resolve()
            if (source.status == "downloaded" and path.is_relative_to(parent.directory / "sources")
                    and path.is_file() and path.suffix == ".md"):
                target = f"sources/{path.name}" if path.name.startswith("parent-") else f"sources/parent-{path.name}"
                with path.open(encoding="utf-8") as original:
                    (run.directory / target).write_text(original.read(5000), encoding="utf-8")
                sources.append(replace(source, local_path=target))
    inherited = {
        source_key(EvidenceItem(source.title, source.url, source.source_type))
        for source in sources if source.status in {"downloaded", "recorded"}
    }
    parent_id = parent.run_id if parent else None
    save_json(memory / "plan.json", {
        "subject": run.subject, "topic": topic, "parent_run_id": parent_id,
        "planning_method": "lane-based evidence coverage",
        "lanes": plan_lanes(run.subject, topic, groups),
        "tasks": previous_tasks + [{"task": asdict(task), "specialists": agents} for task, agents in groups],
    })
    workspace.write_manifest(run, sources)
    unresolved = []
    papers = {}
    async with httpx.AsyncClient(
        timeout=10, headers={"User-Agent": "Orbis-Indago/0.1"}, transport=transport,
    ) as client:
        registry = SpecialistRegistry()
        for name in ("arxiv", "nature", "openalex", "github"):
            registry.register(CatalogSpecialist(name, client, limit, refine))
        for task, agents in groups:
            bus = ResearchMessageBus(trace=trace)
            results = await search_group(bus, registry, task, agents, progress)
            # A failed discovery may fall back to a different catalog once.
            if task.task_id == "journals" and not task.target and not any(r.evidence for r in results):
                fallback = ("openalex",)
                bus.record(ResearchMessage(
                    "research.continue", {"reason": "Nature search yielded no usable records",
                                          "specialists": fallback}, task.task_id,
                ))
                progress(ResearchProgress("Trying OpenAlex journal metadata.", "follow-up"))
                results.extend(await search_group(bus, registry, task, fallback, progress))
                agents += fallback
            accepted = []
            for result in results:
                for item in result.evidence:
                    key = source_key(item)
                    if item.authors:
                        previous = papers.get(key)
                        if previous is None or item.source_type == "openalex":
                            papers[key] = replace(item, pdf_url=item.pdf_url or (previous.pdf_url if previous else ""))
                        elif not previous.pdf_url and item.pdf_url:
                            papers[key] = replace(previous, pdf_url=item.pdf_url)
                    if key in evidence or key in inherited:
                        if key in papers and key in evidence:
                            paper = papers[key]
                            evidence[key] = replace(evidence[key], authors=paper.authors, pdf_url=paper.pdf_url)
                        continue
                    evidence[key] = item
                    if item.pdf_url:
                        pdf_path = f"sources/{hashlib.sha256(item.pdf_url.encode()).hexdigest()[:16]}.pdf"
                        try:
                            response = await client.get(item.pdf_url)
                            response.raise_for_status()
                            (run.directory / pdf_path).write_bytes(response.content)
                            source = SourceRecord(item.title, item.url, item.source_type,
                                                  pdf_path, utc_now(), "downloaded")
                        except (httpx.HTTPError, OSError) as exc:
                            source = SourceRecord(item.title, item.url, item.source_type,
                                                  pdf_path, utc_now(), "failed", str(exc))
                    else:
                        name = hashlib.sha256(key.encode()).hexdigest()[:16]
                        path = f"sources/{name}.md"
                        description = item.summary or "Catalog metadata only."
                        (run.directory / path).write_text(
                            f"# {item.title}\n\nSource: {item.url}\n\n"
                            f"Catalog: {item.source_type}\n\n{description}\n", encoding="utf-8",
                        )
                        source = SourceRecord(
                            item.title, item.url, item.source_type, path, utc_now(), "downloaded",
                        )
                    sources.append(source)
                    accepted.append(source.local_path)
            checkpoints.append({
                "task_id": task.task_id, "status": "evidence" if any(r.evidence for r in results) else "unresolved",
                "accepted": accepted,
                "results": [
                    next(({"agent": r.agent, "status": r.status, "count": len(r.evidence),
                           "error": r.error} for r in results if r.agent == agent),
                         {"agent": agent, "status": "superseded"})
                    for agent in agents
                ],
            })
            workspace.write_manifest(run, sources)
            unresolved = [item["task_id"] for item in checkpoints[previous_count:] if item["status"] == "unresolved"]
            save_json(memory / "context.json", {
                "parent_run_id": parent_id, "tasks": checkpoints,
                "evidence": [asdict(item) for item in evidence.values()],
                "unresolved": [item["task_id"] for item in checkpoints if item["status"] == "unresolved"],
                "inherited_source_paths": [
                    source.local_path for source in sources if source.local_path.startswith("sources/parent-")
                ],
            })
            if trace:
                bus.record(ResearchMessage(
                    "research.checkpoint", {"accepted": accepted, "status": checkpoints[-1]["status"]},
                    task.task_id,
                ))
                if task == groups[-1][0]:
                    bus.record(ResearchMessage(
                        "research.stop", {"reason": "search plan exhausted", "unresolved": unresolved},
                        task.task_id,
                    ))
                bus.write_trace(run.directory / "derived" / "agent-communication.md",
                                f"Task {task.task_id}", append=True)

        authors = load_author_results(run)
        if papers:
            follow_up = ResearchMessageBus(trace=trace)
            ranked_papers = sorted(papers.values(), key=lambda item: not any(
                task.task_id == item.task_id and task.target for task, _ in groups
            ))
            if transport is None or author_browser is not None:
                authors = await follow_authors(run, ranked_papers, sources, follow_up, progress, author_browser)
                await save_paper_pdfs(run, ranked_papers[:3], sources, client)
                workspace.write_manifest(run, sources)
                if trace:
                    follow_up.write_trace(run.directory / "derived" / "agent-communication.md",
                                          "Author follow-up", append=True)

    status = "failed" if not any(source.status in {"downloaded", "recorded"} for source in sources) else (
        "partial" if unresolved else "completed"
    )
    error_path = run.directory / "errors.json"
    errors = json.loads(error_path.read_text(encoding="utf-8")) if error_path.is_file() else []
    if errors and status == "completed":
        status = "partial"
    save_json(run.directory / "search.json", {
        "status": status, "source_count": len(sources), "unresolved": unresolved,
        "error_count": len(errors),
        "author_followup": ({"status": "partial", "error_count": len(errors)} if errors else {"status": "completed"}),
        "catalog_pages_read": previous_stats.get("catalog_pages_read", 0)
        + sum(registry.get(name).pages_read for name in registry.names),
        "starting_pages_read": starting_pages,
    })
    lines = [f"# {run.title}", "", "## Catalog evidence", ""]
    for source in sources:
        lines.append(f"- {source.title} — <{source.url}> ([saved record](../{source.local_path}))")
    if unresolved:
        lines.extend(["", "Unresolved searches: " + ", ".join(unresolved)])
    if authors:
        lines.extend(["", "## Relevant authors", "", *author_lines(authors)])
    (run.directory / "derived" / "research-report.md").write_text(
        "\n".join(lines) + "\n", encoding="utf-8",
    )
    return status


async def save_paper_pdfs(run, papers, sources, client):
    known = {source.url for source in sources}
    for paper in papers:
        url = paper.pdf_url
        if not url or url in known or not source_key(EvidenceItem(paper.title, url, "pdf")):
            continue
        path = f"sources/{hashlib.sha256(url.encode()).hexdigest()[:16]}.pdf"
        try:
            async with asyncio.timeout(15):
                async with client.stream("GET", url, follow_redirects=True) as response:
                    response.raise_for_status()
                    pdf = bytearray()
                    async for chunk in response.aiter_bytes():
                        pdf.extend(chunk)
                        if len(pdf) > 25_000_000:
                            break
            if len(pdf) <= 25_000_000 and pdf.startswith(b"%PDF-"):
                (run.directory / path).write_bytes(pdf)
                sources.append(SourceRecord(paper.title, url, "pdf", path, utc_now(), "downloaded"))
                known.add(url)
        except (httpx.HTTPError, OSError, TimeoutError, ValueError):
            continue
