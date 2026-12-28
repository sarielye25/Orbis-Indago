import json

from research_system.workspace import Workspace, summarize_subject


def test_create_run_has_stable_manifest(tmp_path):
    workspace = Workspace(tmp_path)
    run = workspace.create_run("heuristic learning", feature="research")
    manifest = json.loads((run.directory / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["subject"] == "heuristic learning"
    assert (run.directory / "sources").is_dir()
    assert (run.directory / "conversations").is_dir()
    assert run.title == "A research about heuristic learning"
    assert (run.directory / "session.json").is_file()


def test_subject_summary_removes_url_and_instructions():
    title = summarize_subject("https://danijar.com/dreamer3 based on this project, please search for other papers and blogs")
    assert title == "dreamer3 project"


def test_subject_summary_keeps_url_topic():
    title = summarize_subject("https://danijar.com/dreamer3 search for related robotics papers")
    assert title.startswith("dreamer3")


def test_session_feature_and_custom_title(tmp_path):
    workspace = Workspace(tmp_path)
    run = workspace.create_run("reinforcement learning", feature="research", title="A research about reinforcement learning")
    loaded = workspace.get_run(run.run_id)
    assert loaded.feature == "research"
    assert loaded.title == "A research about reinforcement learning"


def test_missing_run_is_explicit(tmp_path):
    workspace = Workspace(tmp_path)
    try:
        workspace.get_run("missing")
    except (FileNotFoundError, ValueError) as exc:
        assert "missing" in str(exc)
    else:
        raise AssertionError("missing run should raise an error")


def test_run_id_cannot_escape_workspace(tmp_path):
    workspace = Workspace(tmp_path)
    try:
        workspace.get_run("..\\outside")
    except ValueError:
        pass
    else:
        raise AssertionError("path-shaped run id should be rejected")


def test_context_is_persisted(tmp_path):
    workspace = Workspace(tmp_path)
    run = workspace.create_run("heuristic learning")
    workspace.write_context(run, [{"role": "user", "content": "What was tested?"}])
    assert workspace.read_context(run)["messages"][0]["content"] == "What was tested?"


def test_derived_context_records_references(tmp_path):
    workspace = Workspace(tmp_path)
    run = workspace.create_run("heuristic learning")
    workspace.write_context(run, [{
        "role": "assistant",
        "kind": "derived_thinking",
        "content": "The policy changes directly from feedback.",
        "references": ["sources/article.md"],
        "created_at": "now",
    }])
    context = (run.directory / "derived" / "context.md").read_text(encoding="utf-8")
    assert "The policy changes directly from feedback." in context
    assert "sources/article.md" in context
