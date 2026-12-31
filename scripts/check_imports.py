"""Enforce dependency direction between responsibility-focused packages."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

from research_system.api.boundaries import FORBIDDEN_IMPORTS

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "research_system"

def package_name(path: Path) -> str:
    return path.relative_to(SOURCE).parts[0]


def imported_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Import):
        return node.names[0].name if node.names else None
    if isinstance(node, ast.ImportFrom):
        return node.module
    return None


def check_file(path: Path) -> list[str]:
    current = package_name(path)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    errors: list[str] = []
    for node in ast.walk(tree):
        imported = imported_name(node)
        if not imported:
            continue
        normalized = imported.removeprefix("research_system.")
        if any(current == source and (normalized == target or normalized.startswith(target + "."))
               for source, target in FORBIDDEN_IMPORTS):
            errors.append(
                f"{path}:{node.lineno}: {current} may not import {imported}. "
                "Move the dependency behind an established lower-level contract."
            )
    return errors


def main() -> int:
    paths = [Path(value) for value in sys.argv[1:]] or list(SOURCE.rglob("*.py"))
    errors = [error for path in paths if path.is_file() for error in check_file(path)]
    if errors:
        print("\n".join(errors))
    else:
        print("Import boundaries passed.")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
