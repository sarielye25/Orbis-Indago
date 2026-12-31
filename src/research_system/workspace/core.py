from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from ..base.models import ResearchRun, SourceRecord, utc_now


class Workspace:
    FEATURES = ("research",)

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.runs_dir = self.root / "research_runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    def create_run(self, subject: str, feature: str = "research", title: str | None = None) -> ResearchRun:
        if feature not in self.FEATURES:
            raise ValueError(f"Unknown session feature: {feature}. Choose one of: {', '.join(self.FEATURES)}")
        subject = subject.strip()
        if not subject:
            raise ValueError("Session subject cannot be empty")
        run_id = f"{utc_now().replace(':', '').replace('+00:00', 'Z')}-{uuid.uuid4().hex[:8]}"
        directory = self.runs_dir / run_id
        directory.mkdir()
        for name in ("sources", "derived", "retrieval", "conversations", "question_sessions"):
            (directory / name).mkdir()
        created_at = utc_now()
        session_title = title.strip() if title and title.strip() else f"A {feature} about {summarize_subject(subject)}"
        run = ResearchRun(run_id, subject, directory, created_at, feature, session_title)
        self.write_manifest(run, [])
        self.write_context(run, [])
        self.write_session(run)
        return run

    def get_run(self, run_id: str) -> ResearchRun:
        if not run_id or Path(run_id).name != run_id or ".." in run_id:
            raise ValueError(f"Invalid research run id: {run_id}")
        directory = self.runs_dir / run_id
        manifest = directory / "manifest.json"
        if not manifest.is_file():
            raise FileNotFoundError(f"Research run not found: {run_id}")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        feature = data.get("feature", "research")
        title = data.get("title", f"A {feature} about {summarize_subject(data['subject'])}")
        return ResearchRun(run_id, data["subject"], directory, data["created_at"], feature, title)

    def list_runs(self) -> list[ResearchRun]:
        runs = []
        for directory in self.runs_dir.iterdir():
            try:
                runs.append(self.get_run(directory.name))
            except (OSError, ValueError, KeyError):
                continue
        return sorted(runs, key=lambda run: run.created_at, reverse=True)

    def write_session(self, run: ResearchRun) -> None:
        payload = {
            "session_id": run.run_id,
            "feature": run.feature,
            "title": run.title,
            "subject": run.subject,
            "created_at": run.created_at,
        }
        (run.directory / "session.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    def write_context(self, run: ResearchRun, messages: list[dict[str, str]]) -> None:
        target = run.directory / "conversations" / "context.json"
        project_messages = messages
        derived = [message for message in project_messages if message.get("kind") == "derived_thinking"]
        payload = {
            "run_id": run.run_id,
            "subject": run.subject,
            "messages": project_messages,
            "derived_thinking": derived,
        }
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        self.write_derived_context(run, derived)

    def write_derived_context(self, run: ResearchRun, derived: list[dict]) -> None:
        target = run.directory / "derived" / "context.md"
        lines = [f"# {run.title}", "", f"Subject: {run.subject}", "", "## Derived thinking", ""]
        if not derived:
            lines.append("No derived thinking has been recorded yet.")
        for item in derived:
            lines.extend([
                f"### {item.get('created_at', 'unknown time')}",
                "",
                item.get("content", ""),
                "",
                "References: " + (", ".join(item.get("references", [])) or "none recorded"),
                "Unresolved references: " + (", ".join(item.get("unresolved_references", [])) or "none"),
                "",
            ])
        target.write_text("\n".join(lines), encoding="utf-8")

    def read_context(self, run: ResearchRun) -> dict:
        target = run.directory / "conversations" / "context.json"
        if not target.is_file():
            return {"run_id": run.run_id, "subject": run.subject, "messages": []}
        return json.loads(target.read_text(encoding="utf-8"))

    def write_question_session(self, run: ResearchRun, payload: dict) -> Path:
        """Persist question history without adding it to project context."""
        target = run.directory / "question_sessions" / f"{payload['session_id']}.json"
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return target

    def write_manifest(self, run: ResearchRun, sources: list[SourceRecord]) -> None:
        payload = {
            "run_id": run.run_id,
            "subject": run.subject,
            "created_at": run.created_at,
            "feature": run.feature,
            "title": run.title,
            "sources": [source.__dict__ for source in sources],
        }
        target = run.directory / "manifest.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(target)

    def read_sources(self, run: ResearchRun) -> list[SourceRecord]:
        data = json.loads((run.directory / "manifest.json").read_text(encoding="utf-8"))
        return [SourceRecord(**item) for item in data.get("sources", [])]


def safe_filename(value: str, fallback: str = "source") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-.")
    return cleaned[:100] or fallback


def summarize_subject(subject: str) -> str:
    url_topics = re.findall(r"https?://[^\s/]+/([^\s/?#]+)", subject, flags=re.I)
    text = re.sub(r"https?://\S+", "", subject, flags=re.I)
    text = re.sub(r"\b(based on|please|search for|find|look for|gather|collect)\b", " ", text, flags=re.I)
    text = re.sub(r"\b(papers?|blogs?|github repos?(itories)?|repositories|reports?)\b", " ", text, flags=re.I)
    text = re.sub(r"\b(and|or|other|this|webpage|closely|related)\b", " ", text, flags=re.I)
    text = re.sub(r"[^A-Za-z0-9 ]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" ,.;:-")
    words = text.split()[:8]
    if url_topics:
        words = [re.sub(r"[-_]+", " ", url_topics[0])] + words
    return " ".join(dict.fromkeys(words)) or "research topic"
