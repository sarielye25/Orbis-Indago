from research_system.retrieval import RetrievedAnswer, resolve_references


def test_paperqa_references_resolve_against_manifest():
    refs, unresolved = resolve_references(
        "Evidence from Dreamer at sources/dreamer.md",
        [{"title": "Dreamer", "url": "https://example.com", "local_path": "sources/dreamer.md"}],
    )
    assert refs == ["sources/dreamer.md"]
    assert unresolved == []


def test_paperqa_unresolved_citation_is_preserved():
    refs, unresolved = resolve_references(
        "Citation [Unknown 2024]",
        [{"title": "Dreamer", "url": "https://example.com", "local_path": "sources/dreamer.md"}],
    )
    assert refs == []
    assert unresolved == ["Citation [Unknown 2024]"]


def test_retrieved_answer_is_structured_without_changing_text():
    answer = RetrievedAnswer("The answer", ["sources/a.md"], [])
    assert answer.text == "The answer"
