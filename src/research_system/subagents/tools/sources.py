from __future__ import annotations

import html
import hashlib
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from ...base.models import SourceRecord, utc_now
from ...workspace import safe_filename


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip_depth += 1
        elif not self.skip_depth and tag in {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg"} and self.skip_depth:
            self.skip_depth -= 1
        elif not self.skip_depth and tag in {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip_depth:
            self.parts.append(data)

    def text(self) -> str:
        text = html.unescape("".join(self.parts))
        lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
        return "\n".join(line for line in lines if line)


def fetch_source(url: str, destination: Path, title: str | None = None) -> SourceRecord:
    (destination / "sources").mkdir(parents=True, exist_ok=True)
    retrieved_at = utc_now()
    base_name = safe_filename(title or urllib.parse.urlparse(url).path.rsplit("/", 1)[-1] or "source")
    filename = f"{base_name}-{hashlib.sha1(url.encode('utf-8')).hexdigest()[:10]}"
    request = urllib.request.Request(url, headers={"User-Agent": "research-system/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            content_type = response.headers.get_content_type()
            payload = response.read()
        is_pdf = content_type == "application/pdf" or url.lower().split("?", 1)[0].endswith(".pdf")
        if is_pdf:
            relative = Path("sources") / f"{filename}.pdf"
            (destination / relative).write_bytes(payload)
            source_type = "pdf"
        else:
            relative = Path("sources") / f"{filename}.md"
            extractor = _TextExtractor()
            extractor.feed(payload.decode("utf-8", errors="replace"))
            content = f"# {title or filename}\n\nSource: {url}\n\n{extractor.text()}\n"
            (destination / relative).write_text(content, encoding="utf-8")
            source_type = "web"
        return SourceRecord(title or filename, url, source_type, str(relative), retrieved_at, "downloaded")
    except Exception as exc:
        relative = Path("sources") / f"{filename}.error.txt"
        (destination / relative).write_text(f"URL: {url}\nError: {exc}\n", encoding="utf-8")
        return SourceRecord(title or filename, url, "unknown", str(relative), retrieved_at, "failed", str(exc))

