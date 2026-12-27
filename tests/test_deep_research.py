import json
import os
import sys

from research_system.deep_research import LangGraphOpenDeepResearch, OpenDeepResearchAdapter


def test_deep_research_adapter_reads_source_json(tmp_path):
    script = tmp_path / "researcher.py"
    script.write_text(
        "import json; print(json.dumps({'sources': [{'title': 'Dreamer', 'url': 'https://example.com'}]}))",
        encoding="utf-8",
    )
    adapter = OpenDeepResearchAdapter(f'"{sys.executable}" "{script}"')
    results = adapter.search("reinforcement learning in robotics")
    assert results[0].title == "Dreamer"


def test_deep_research_adapter_rejects_invalid_json(tmp_path):
    script = tmp_path / "bad.py"
    script.write_text("print('not json')", encoding="utf-8")
    adapter = OpenDeepResearchAdapter(f'"{sys.executable}" "{script}"')
    try:
        adapter.search("test")
    except json.JSONDecodeError:
        pass
    else:
        raise AssertionError("invalid provider output should be rejected")


def test_langgraph_report_text_extraction():
    report = LangGraphOpenDeepResearch._extract_text({"values": {"messages": [{"content": "final report"}]}})
    assert report == "final report"


def test_command_adapter_accepts_report_with_urls(tmp_path):
    script = tmp_path / "report.py"
    script.write_text("import json; print(json.dumps({'report': 'See https://example.com/paper'}))", encoding="utf-8")
    adapter = OpenDeepResearchAdapter(f'"{sys.executable}" "{script}"')
    assert adapter.search("subject")[0].url == "https://example.com/paper"
