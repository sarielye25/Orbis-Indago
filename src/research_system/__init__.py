"""Research gathering and source-grounded questioning harness."""

__version__ = "0.1.0"

# Legacy module names remain importable while the implementation lives in
# responsibility-specific packages. New code should use the package paths.
import importlib
import sys

_COMPATIBILITY_MODULES = {
    "models": ".base.models",
    "orchestration": ".agent.orchestrator",
    "agent_context": ".agent.context",
    "research": ".agent.research",
    "conversation": ".session.conversation",
    "retrieval": ".subagents.tools.retrieval",
    "sources": ".subagents.tools.sources",
    "search": ".subagents.tools.search",
    "web_search": ".subagents.tools.web_search",
    "deep_research": ".subagents.deep_research",
    "provider": ".providers",
    "terminal": ".tui",
    "authors": ".subagents.authors.authors",
    "catalogs": ".subagents.catalogs.catalogs",
}

for _name, _target in _COMPATIBILITY_MODULES.items():
    _module = importlib.import_module(_target, __name__)
    sys.modules.setdefault(f"{__name__}.{_name}", _module)
    globals()[_name] = _module
