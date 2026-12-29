import asyncio
import json

import httpx

from research_system import conversation
from research_system.cli import ResearchChat
from research_system.workspace import Workspace


def test_dreamer_conversation_reuses_session_and_refreshes_question_context(tmp_path, monkeypatch):
    workspace = Workspace(tmp_path)
    run = workspace.create_run("DreamerV3")
    other = workspace.create_run("Private corpus")
    (other.directory / "sources" / "private.md").write_text("Private corpus secret", encoding="utf-8")
    requests = []

    class Model:
        def complete(self, prompt):
            assert "Private corpus secret" not in prompt
            data = json.loads(prompt.split("\n")[-1])
            if prompt.startswith("You are the lead"):
                request = data["request"]
                if request == "DreamerV3":
                    return json.dumps({"route": "search", "tasks": [
                        {"catalogs": ["github"], "query": "DreamerV3"},
                    ]})
                if "robots" in request:
                    assert any("Start with the official" in turn["text"] for turn in data["history"])
                    return json.dumps({"route": "both", "tasks": [
                        {"catalogs": ["openalex"], "query": "DreamerV3 robots"},
                    ]})
                return '{"route":"question"}'
            if prompt.startswith("Review the search"):
                return '{"tasks":[]}'
            if prompt.startswith("You are the catalog"):
                return '{"query":""}'
            question = data["question"]
            if not data["tool_results"]:
                requests.append(data)
                return '{"tool":"retrieve","query":"DreamerV3"}'
            assert data["tool_results"][0]["result"]
            if "robots" in question:
                return '{"answer":"Add the robot study [2].","citations":["2"],"suggested_search":"Check hardware results"}'
            return '{"answer":"Start with the official implementation [1].","citations":["1"]}'

    def response(request):
        if request.url.host == "api.github.com":
            return httpx.Response(200, json={"items": [{
                "full_name": "official/DreamerV3", "html_url": "https://github.com/official/dreamerv3",
                "description": "Official DreamerV3 implementation",
            }]})
        return httpx.Response(200, json={"results": [{
            "display_name": "DreamerV3 on robots", "doi": "https://doi.org/10.123/example",
        }]})

    real_collect = conversation.collect

    async def collect(*args, **kwargs):
        return await real_collect(*args, **kwargs, transport=httpx.MockTransport(response))

    monkeypatch.setattr(conversation, "collect", collect)
    monkeypatch.setattr("research_system.cli.configured_model", Model)

    async def scenario():
        chat = ResearchChat(workspace, run)
        assert "Added 1 source" in await chat.turn("DreamerV3", initial=True)
        first = await chat.turn("Where do you recommend I start?")
        assert "Start with the official implementation [1]" in first
        assert "Start with the official" in await chat.turn("/question Why start there?")
        result = await chat.turn("Find more work on real robots and update the recommendation.")
        assert "Added 1 source" in result and "Add the robot study [2]" in result
        assert len(workspace.read_sources(run)) == 2
        reopened = ResearchChat(workspace, run)
        assert reopened.messages[-1]["suggested_search"] == "Check hardware results"
        assert all(len(data["tool_results"]) == 0 for data in requests)
        assert requests[-1]["source_count"] == 2
        assert "tool_results" not in (run.directory / "conversations/context.json").read_text(encoding="utf-8")
        assert len(workspace.list_runs()) == 2

    asyncio.run(scenario())
