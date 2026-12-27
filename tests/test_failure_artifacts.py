import sys

from research_system.cli import gather


def test_failed_deep_research_leaves_inspectable_run(tmp_path, monkeypatch):
    script = tmp_path / "fail.py"
    script.write_text("raise SystemExit('service unavailable')", encoding="utf-8")
    monkeypatch.setenv("OPEN_DEEP_RESEARCH_COMMAND", f'"{sys.executable}" "{script}"')
    result = gather(type("Args", (), {
        "workspace": str(tmp_path), "subject": "test subject", "seed_url": [],
        "search": False, "deep_research": True, "deep_research_api": False, "limit": 3,
    })())
    assert result == 0
    runs = list((tmp_path / "research_runs").iterdir())
    assert len(runs) == 1
    assert 'failed' in (runs[0] / "search.json").read_text(encoding="utf-8")
    assert (runs[0] / "error.json").is_file()
