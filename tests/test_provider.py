import json

from research_system.provider import run_with_retry
from research_system.providers import OpenAICompatibleModel, ResponsesModel, configured_model


def test_configured_model_uses_ccmirror_responses(tmp_path, monkeypatch):
    for key in ("LLM_BASE_URL", "OPENAI_BASE_URL", "LLM_MODEL", "LLM_API", "LLM_API_KEY", "CCMIRROR_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    (tmp_path / "config.toml").write_text(
        'model = "mirror-test"\nmodel_provider = "mirror"\n'
        '[model_providers.mirror]\nbase_url = "https://api.claudecodemirror.com/api/openai"\n',
        encoding="utf-8",
    )
    model = configured_model()
    assert isinstance(model, ResponsesModel)
    assert model.model == "mirror-test"

    def respond(request, timeout):
        from io import BytesIO

        assert request.full_url.endswith("/api/openai/responses")
        assert json.loads(request.data)["stream"] is True
        return BytesIO(
            b'data: {"type":"response.output_text.delta","delta":"OK"}\n'
            b'data: {"type":"response.completed"}\n'
        )

    monkeypatch.setattr("urllib.request.urlopen", respond)
    assert model.complete("Reply with OK.") == "OK"

    monkeypatch.setenv("LLM_BASE_URL", "https://example.com/v1/chat/completions")
    monkeypatch.setenv("LLM_MODEL", "compatible-test")
    compatible = configured_model()
    assert isinstance(compatible, OpenAICompatibleModel)
    assert compatible.model == "compatible-test"
    assert compatible.base_url == "https://example.com/v1/chat/completions"


def test_retry_repeats_transient_failure():
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("503 unavailable")
        return "ok"

    assert run_with_retry(flaky, attempts=3, delays=(0, 0)) == "ok"
    assert len(calls) == 3


def test_retry_does_not_repeat_permanent_failure():
    calls = []

    def broken():
        calls.append(1)
        raise ValueError("invalid query")

    try:
        run_with_retry(broken, attempts=3, delays=(0, 0))
    except ValueError:
        pass
    else:
        raise AssertionError("permanent error should be raised")
    assert len(calls) == 1
