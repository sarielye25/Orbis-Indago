import pytest

from research_system.api.boundaries import FORBIDDEN_IMPORTS
from research_system.bus import ResearchMessage


def test_boundary_record_names_provider_and_bus_rules():
    assert ("bus", "providers") in FORBIDDEN_IMPORTS
    assert ("providers", "bus") in FORBIDDEN_IMPORTS


def test_message_rejects_empty_boundary_identifiers():
    with pytest.raises(ValueError):
        ResearchMessage("", {}, "task-1")
    with pytest.raises(ValueError):
        ResearchMessage("research.task", {}, "")
