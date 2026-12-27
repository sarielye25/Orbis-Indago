from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class SourceRecord:
    title: str
    url: str
    source_type: str
    local_path: str
    retrieved_at: str
    status: str
    error: str | None = None


@dataclass(frozen=True)
class ResearchRun:
    run_id: str
    subject: str
    directory: Path
    created_at: str
    feature: str = "research"
    title: str = ""
