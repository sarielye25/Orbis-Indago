import asyncio
import json

import httpx
import pytest

from research_system.research import collect
from research_system.cli import ResearchChat
from research_system.retrieval import retrieve
from research_system.workspace import Workspace


def test_tavily_discovery_passes_github_filter_and_returns_browser_candidates():
    from research_system.authors import discover_candidates
    from research_system.web_search import TavilySearch

    async def scenario():
        queries = []

        def response(request):
            assert str(request.url) == "https://api.tavily.com/search"
            assert request.headers["Authorization"] == "Bearer test-key"
            payload = json.loads(request.content)
            assert payload["include_domains"] == ["github.com"]
            queries.append(payload["query"])
            return httpx.Response(200, json={"results": [{"url": "https://github.com/danijar/dreamerv3",
                                                          "title": "DreamerV3", "content": "Danijar Hafner"}]})

        async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
            hits = await discover_candidates(TavilySearch(client, "test-key"), "repository", "Dreamer", [
                {"key": "danijar", "name": "Danijar Hafner", "paper": "Mastering Diverse Domains through World Models"},
            ])
        assert queries == ['"Danijar Hafner" "Mastering Diverse Domains through World Models"', '"Danijar Hafner" Dreamer']
        assert hits["danijar"][0] == [{"url": "https://github.com/danijar/dreamerv3", "text": "DreamerV3 Danijar Hafner"}]

    asyncio.run(scenario())


def test_arxiv_rate_limit_is_reported_and_requests_are_spaced(tmp_path, monkeypatch):
    from research_system.orchestration import ResearchTask

    interval = 0.04
    monkeypatch.setattr("research_system.catalogs.ARXIV_REQUEST_INTERVAL", interval)

    async def scenario():
        requests = []
        progress = []

        def response(request):
            requests.append(asyncio.get_running_loop().time())
            return httpx.Response(429)

        workspace = Workspace(tmp_path)
        run = workspace.create_run("Dreamer in reinforcement learning")
        groups = [(ResearchTask(str(i), "Find papers", "Dreamer reinforcement learning"), ("arxiv",))
                  for i in range(2)]
        await collect(workspace, run, groups=groups, progress=progress.append,
                      transport=httpx.MockTransport(response))
        assert len(requests) == 2
        assert requests[1] - requests[0] >= interval
        assert progress.count("arXiv rate limited the search (HTTP 429).") == 2

    asyncio.run(scenario())


def test_author_followup_handoff_and_source_listing(tmp_path):
    async def scenario():
        workspace = Workspace(tmp_path)
        run = workspace.create_run("World models")
        calls = []

        def response(request):
            if request.url.path == "/paper.pdf":
                return httpx.Response(200, content=b"%PDF-example")
            return httpx.Response(200, text="""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
                <title>World model paper</title><id>https://arxiv.org/abs/1234.5678</id>
                <author><name>First Author</name></author><author><name>Second Author</name></author>
                <link title="pdf" href="https://arxiv.org/paper.pdf"/>
            </entry><entry>
                <title>Related world model paper</title><id>https://arxiv.org/abs/1234.5679</id>
                <author><name>First Author</name></author>
            </entry></feed>""")

        async def browser(executable, kind, topic, candidates):
            calls.append((kind, [candidate["name"] for candidate in candidates]))
            assert candidates[0]["related_paper_urls"] == ["https://arxiv.org/abs/1234.5679"]
            if kind == "repository":
                assert candidates[0]["homepages"] == ["https://example.org/author"]
                return []
            return [{"candidate_key": candidates[0]["key"], "url": "https://example.org/writeup",
                     "title": "Project write-up", "kind": "blog", "paper": "World model paper",
                     "match": "Names the paper", "body": "Project details."},
                    {"candidate_key": candidates[0]["key"], "url": "https://example.org/author",
                     "title": "First Author", "kind": "homepage", "paper": "World model paper",
                     "match": "Linked from the project page", "body": "",
                     "bio": ["Previously a research scientist."]}]

        from research_system.orchestration import ResearchTask

        await collect(workspace, run, trace=True, author_browser=browser,
                      groups=[(ResearchTask("paper", "Find papers", "world models"), ("arxiv",))],
                      transport=httpx.MockTransport(response))
        assert calls == [("blog", ["First Author"]), ("repository", ["First Author"])]
        trace = (run.directory / "derived/agent-communication.md").read_text(encoding="utf-8")
        assert "research.paper.authors" in trace and "Second Author" in trace
        assert "research.authors.selected" in trace and "research.blog.result" in trace
        assert {source.source_type for source in workspace.read_sources(run)} == {"arxiv", "blog", "pdf"}
        listing = ResearchChat(workspace, run, False).respond("/sources")
        assert listing.index("Project write-up") < listing.index("Relevant authors") < listing.index("First Author")
        assert "Previously a research scientist." in listing
        assert "Second Author" not in listing

    asyncio.run(scenario())


@pytest.mark.parametrize("api_key", [None, "test-openalex-key"])
def test_catalog_run_cancels_pending_request_and_reuses_evidence(tmp_path, monkeypatch, api_key):
    monkeypatch.setattr("research_system.catalogs.ARXIV_REQUEST_INTERVAL", 0)
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    if api_key:
        monkeypatch.setenv("OPENALEX_API_KEY", api_key)

    async def scenario():
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def response(request):
            host = request.url.host
            expected_auth = f"Bearer {api_key}" if api_key and host == "api.openalex.org" else None
            assert request.headers.get("Authorization") == expected_auth
            assert "api_key" not in request.url.params
            if host == "api.crossref.org":
                started.set()
                try:
                    await asyncio.sleep(60)
                finally:
                    cancelled.set()
            if host == "export.arxiv.org":
                targeted = request.url.params["search_query"].startswith("ti:")
                if targeted:
                    await started.wait()
                title = "A specific world model paper" if targeted else "Dreamer exploration study"
                return httpx.Response(200, text=f"""
                    <feed xmlns="http://www.w3.org/2005/Atom"><entry>
                    <title>{title}</title><id>https://arxiv.org/abs/1234.5678v1</id>
                    <summary>Uses an ensemble disagreement reward for exploration.</summary>
                    </entry></feed>
                """)
            if host == "api.github.com":
                return httpx.Response(200, json={"items": [{
                    "full_name": "example/dreamer", "html_url": "https://github.com/example/dreamer",
                }]})
            return httpx.Response(200, json={"results": [{
                "display_name": "Duplicate paper", "doi": "https://doi.org/10.48550/arXiv.1234.5678",
            }]})

        workspace = Workspace(tmp_path)
        parent = workspace.create_run('Find "A specific world model paper"')
        child = workspace.create_run("Ensemble exploration")
        status = await asyncio.wait_for(collect(
            workspace, child, parent=parent, trace=True, transport=httpx.MockTransport(response),
        ), timeout=3)
        # A quoted title in the current request triggers a two-catalog race.
        exact = workspace.create_run('Find "A specific world model paper"')
        progress = []
        assert await asyncio.wait_for(collect(
            workspace, exact, parent=child, trace=True, transport=httpx.MockTransport(response),
            progress=progress.append,
        ), timeout=3) == "completed"
        assert status == "completed"
        assert cancelled.is_set()
        trace = (exact.directory / "derived/agent-communication.md").read_text(encoding="utf-8")
        assert "research.accepted" in trace
        assert "research.cancel_requested" in trace
        assert "research.cancelled" in trace
        assert progress[0] == "Planned 4 research tasks with 6 specialist assignments."
        assert progress[1:3] == [
            "Assigned arxiv · Resolve a specific paper · A specific world model paper",
            "Assigned nature · Resolve a specific paper · A specific world model paper",
        ]
        assert progress[0].category == "planning"
        assert [message.category for message in progress[1:3]] == ["assignment", "assignment"]
        cancelled_lookup = next(message for message in progress if message.startswith("Stopping the duplicate"))
        assert cancelled_lookup.category == "follow-up"
        context = json.loads((exact.directory / "memory/context.json").read_text(encoding="utf-8"))
        assert context["parent_run_id"] == child.run_id
        stats = json.loads((exact.directory / "search.json").read_text(encoding="utf-8"))
        assert stats["catalog_pages_read"] == 5
        assert stats["starting_pages_read"] == 0
        assert context["inherited_source_paths"]
        assert len(workspace.read_sources(exact)) == 2
        assert retrieve(exact.directory, "ensemble disagreement reward")

    asyncio.run(scenario())
