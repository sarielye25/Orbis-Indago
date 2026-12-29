import asyncio
import json

import httpx
import pytest

from research_system.research import collect
from research_system.retrieval import retrieve
from research_system.workspace import Workspace


@pytest.mark.parametrize("api_key", [None, "test-openalex-key"])
def test_catalog_run_cancels_pending_request_and_reuses_evidence(tmp_path, monkeypatch, api_key):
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
