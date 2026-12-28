from research_system.deep_research import LangGraphOpenDeepResearch


def test_health_reports_unavailable_service():
    client = LangGraphOpenDeepResearch("http://127.0.0.1:1")
    healthy, message = client.health()
    assert healthy is False
    assert "unavailable" in message
