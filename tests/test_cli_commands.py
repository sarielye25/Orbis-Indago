from research_system.workspace import Workspace


def test_only_research_feature_is_available():
    assert Workspace.FEATURES == ("research",)
