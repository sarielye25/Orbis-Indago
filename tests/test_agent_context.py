from research_system.agent_context import SpecialistContextBuilder
from research_system.orchestration import ResearchTask


def test_specialist_context_is_fresh_and_bounded():
    task = ResearchTask("t1", "Find papers", "robot learning")
    context = SpecialistContextBuilder("arxiv", "Search papers", max_context_chars=100).build(task, {"long": "x" * 1000})
    assert context.messages[0]["role"] == "system"
    assert len(context.messages[1]["content"]) < 1300


def test_context_builder_rejects_tiny_limit():
    try:
        SpecialistContextBuilder("arxiv", "Search", max_context_chars=99)
    except ValueError:
        pass
    else:
        raise AssertionError("tiny context limits should be rejected")
