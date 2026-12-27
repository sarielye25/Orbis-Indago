import json

from research_system.retrieval import retrieve
from research_system.workspace import Workspace


def test_retrieval_returns_matching_source(tmp_path):
    workspace = Workspace(tmp_path)
    run = workspace.create_run("code versus neural networks")
    source = run.directory / "sources" / "article.md"
    source.write_text("Heuristic search can replace a learned network in this example.", encoding="utf-8")
    manifest = json.loads((run.directory / "manifest.json").read_text(encoding="utf-8"))
    manifest["sources"] = [{
        "title": "Article",
        "url": "https://example.com",
        "source_type": "web",
        "local_path": "sources/article.md",
        "retrieved_at": "2026-01-01T00:00:00+00:00",
        "status": "recorded",
        "error": None,
    }]
    (run.directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    matches = retrieve(run.directory, "heuristic search")
    assert matches[0][0].title == "Article"
