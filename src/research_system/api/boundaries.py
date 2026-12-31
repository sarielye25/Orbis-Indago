"""Dependency rules for the responsibility-focused source packages.

These declarations describe the architecture. ``scripts/check_imports.py``
executes them against the source tree.
"""

FORBIDDEN_IMPORTS: frozenset[tuple[str, str]] = frozenset({
    ("base", "providers"),
    ("base", "bus"),
    ("bus", "providers"),
    ("bus", "tui"),
    ("providers", "bus"),
    ("providers", "tui"),
})

