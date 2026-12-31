"""Keep developer machine provider settings out of deterministic tests."""

import pytest


@pytest.fixture(autouse=True)
def isolate_provider_environment(monkeypatch):
    for name in (
        "LLM_BASE_URL",
        "OPENAI_BASE_URL",
        "LLM_API",
        "LLM_API_KEY",
        "OPENAI_API_KEY",
        "CCMIRROR_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
