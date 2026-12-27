from research_system.sources import fetch_source


def test_source_filenames_are_unique_for_same_title(tmp_path, monkeypatch):
    class Response:
        headers = type("Headers", (), {"get_content_type": lambda self: "text/html"})()

        def read(self):
            return b"<html><body><h1>Source</h1></body></html>"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: Response())
    first = fetch_source("https://example.com/a", tmp_path, "Starting source")
    second = fetch_source("https://example.com/b", tmp_path, "Starting source")
    assert first.local_path != second.local_path
