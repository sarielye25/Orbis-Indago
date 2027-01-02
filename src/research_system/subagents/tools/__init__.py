"""Tools used by research sub-agents."""

from .search import SearchResult, search_web
from .web_search import WebSearchError

__all__ = ["SearchResult", "WebSearchError", "search_web"]
