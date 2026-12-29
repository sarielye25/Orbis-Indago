import json

from research_system.cli import chat
from research_system.models import SourceRecord
from research_system.workspace import Workspace
from research_system.retrieval import retrieve


def test_chat_persists_question_and_evidence_fallback(tmp_path, monkeypatch, capsys):
    workspace = Workspace(tmp_path)
    run = workspace.create_run("heuristic learning")
    source = run.directory / "sources" / "notes.md"
    source.write_text("Heuristic learning updates policy code from feedback.", encoding="utf-8")
    workspace.write_manifest(run, [SourceRecord("Notes", "https://example.com", "web", "sources/notes.md", "now", "downloaded")])
    answers = iter(["/question", "What updates policy code?", "exit"])
    monkeypatch.setattr("research_system.cli.configured_model", lambda: None)
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    chat(type("Args", (), {"workspace": str(tmp_path), "run_id": run.run_id, "paperqa": False})())
    output = capsys.readouterr().out
    assert "The questioning model is unavailable" in output
    assert "https://example.com" in output
    assert "Heuristic learning updates policy code from feedback" not in output
    context = workspace.read_context(run)
    assert context["subject"] == "heuristic learning"
    assert len(context["messages"]) == 2


def test_retrieval_isolated_to_selected_run(tmp_path):
    workspace = Workspace(tmp_path)
    first = workspace.create_run("first subject")
    second = workspace.create_run("second subject")
    source = second.directory / "sources" / "private.md"
    source.write_text("Only the second subject contains this private phrase.", encoding="utf-8")
    workspace.write_manifest(second, [SourceRecord("Private", "https://example.com/private", "web", "sources/private.md", "now", "downloaded")])
    assert retrieve(first.directory, "private phrase") == []
