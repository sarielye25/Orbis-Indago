from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
import json
from pathlib import Path

from ...base.models import SourceRecord


class PaperQARetriever:
    """Optional PaperQA2 adapter for a persisted run directory."""

    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.sources = list(manifest.get("sources", []))
        try:
            from paperqa import Settings
            self._ask = __import__("paperqa", fromlist=["ask"]).ask
            self._settings = Settings(agent={"index": {"paper_directory": str(run_dir / "sources")}})
        except ImportError as exc:
            raise RuntimeError("Install paper-qa to use the PaperQA retriever") from exc

    def ask(self, question: str) -> "RetrievedAnswer":
        response = self._ask(question, settings=self._settings)
        text = getattr(response, "formatted_answer", str(response))
        citation_text = _paperqa_citation_text(response)
        references, unresolved = resolve_references(citation_text, self.sources)
        return RetrievedAnswer(text, references, unresolved)


@dataclass(frozen=True)
class RetrievedAnswer:
    text: str
    references: list[str]
    unresolved_references: list[str]


def _paperqa_citation_text(response: object) -> str:
    context = getattr(response, "context", None)
    if context is None:
        return ""
    if isinstance(context, str):
        return context
    if isinstance(context, (list, tuple)):
        parts = []
        for item in context:
            if isinstance(item, str):
                parts.append(item)
            else:
                parts.append(str(getattr(item, "text", item)))
        return "\n".join(parts)
    return str(context)


def resolve_references(citation_text: str, sources: list[dict]) -> tuple[list[str], list[str]]:
    references: list[str] = []
    unresolved: list[str] = []
    lowered = citation_text.lower()
    for source in sources:
        local_path = source.get("local_path", "")
        url = source.get("url", "")
        title = source.get("title", "")
        if any(value and value.lower() in lowered for value in (local_path, url, title)):
            references.append(local_path)
    if citation_text and not references:
        unresolved.append(citation_text)
    return list(dict.fromkeys(references)), unresolved


def _terms(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]{2,}", text.casefold()))


def retrieve(run_dir: Path, question: str, limit: int = 5) -> list[tuple[SourceRecord, str]]:
    import json

    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    wanted = _terms(question)
    if not wanted:
        return []
    ranked: list[tuple[int, SourceRecord, str]] = []
    for item in manifest.get("sources", []):
        source = SourceRecord(**item)
        if source.status not in {"downloaded", "recorded"}:
            continue
        path = (run_dir / source.local_path).resolve()
        if not path.is_relative_to(run_dir.resolve()):
            continue
        if not path.is_file() or path.suffix.lower() not in {".md", ".txt", ".pdf"}:
            continue
        if path.suffix.lower() == ".pdf":
            try:
                from pypdf import PdfReader
                text = "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
            except ImportError:
                continue
            except Exception:
                continue
        else:
            text = path.read_text(encoding="utf-8", errors="replace")
        passages = [text[start:start + 4000] for start in range(0, len(text), 3500)]
        if passages:
            passage = max(passages, key=lambda part: len(wanted & _terms(part)))
            matches = len(wanted & _terms(passage))
            if matches:
                title_matches = len(wanted & _terms(source.title))
                ranked.append((matches + 2 * title_matches, source, passage))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [(source, text) for _, source, text in ranked[:limit]]
