"""Select paper authors and collect related public web sources."""

import asyncio
import hashlib
import json
import shutil
import unicodedata
from pathlib import Path
from uuid import uuid4

from ...bus import ResearchMessage
from ...base.models import SourceRecord, utc_now
from ..tools.web_search import WebSearchError


def author_name_key(name):
    return "".join(c for c in unicodedata.normalize("NFKD", name.casefold()) if c.isalnum())


def select_authors(papers):
    candidates = []
    seen = set()
    for paper in papers[:3]:
        for index, author in enumerate(paper.authors):
            name = author.get("name")
            normalized = " ".join((name or "").split())
            tokens = normalized.casefold().split()
            if (not normalized or len(normalized) < 3 or not any(char.isalpha() for char in normalized)
                    or len(tokens) == 2 and tokens[0] == tokens[1]
                    or (index and not author.get("corresponding"))):
                continue
            name = normalized
            key = author.get("orcid") or author.get("id") or author_name_key(name)
            if key in seen:
                continue
            seen.add(key)
            candidates.append({**author, "key": key, "paper": paper.title, "paper_url": paper.url})
    for candidate in candidates:
        name = author_name_key(candidate["name"])
        candidate["related_paper_urls"] = [
            paper.url for paper in papers if paper.url != candidate["paper_url"] and any(
                (author.get("orcid") == candidate["orcid"] if author.get("orcid") and candidate.get("orcid")
                 else author_name_key(author.get("name") or "") == name)
                for author in paper.authors
            )
        ][:3]
    return candidates[:5]


async def search_browser(executable, kind, topic, candidates, *, discovered=None):
    space = f"Indago {kind} {uuid4().hex[:8]}"
    payload = json.dumps({"space": space, "kind": kind, "topic": topic, "candidates": candidates,
                          "discovered": discovered})
    script = Path(__file__).parents[1].joinpath("tools", "author_browser.js").read_text(encoding="utf-8")
    process = await asyncio.create_subprocess_exec(
        executable, "nodejs", stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(150):
            stdout, stderr = await process.communicate((f"const input = {payload};\n" + script).encode())
    except TimeoutError as exc:
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise WebSearchError("ego-browser", "Ego Lite exceeded the 150 second limit",
                             error_type="timeout", retryable=True) from exc
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()
            await process.wait()
        raise
    prefix = b"ORBIS_AUTHOR_RESULTS "
    line = next((line for line in stdout.splitlines() if line.startswith(prefix)), None)
    if process.returncode or line is None:
        detail = stderr.decode("utf-8", errors="replace")[:500].strip()
        message = "Ego Lite did not return browser results"
        if detail:
            message += f": {detail}"
        raise WebSearchError("ego-browser", message, error_type="process", retryable=True)
    try:
        return json.loads(line[len(prefix):])
    except json.JSONDecodeError as exc:
        raise WebSearchError("ego-browser", "Ego Lite returned invalid JSON results",
                             error_type="invalid_response") from exc


def load_author_results(run):
    path = run.directory / "sources" / "relevant-authors.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def author_lines(authors):
    lines = []
    for author in authors:
        roles = [role for role in (author.get("position"), "corresponding" if author.get("corresponding") else None)
                 if role in {"first", "last", "corresponding"}]
        suffix = f" ({', '.join(roles)} author)" if roles else ""
        lines.append(f"- {author['name']}{suffix} · {author['paper']}")
        if author.get("affiliations"):
            lines.append(f"  Paper affiliation · {', '.join(author['affiliations'])}")
        for match in author["matches"]:
            lines.append(f"  {match['kind']} · {match['url']} · {match['match']}")
            lines.extend(f"    {detail}" for detail in match.get("bio", []))
        if not author["matches"]:
            lines.append("  No matches from the completed searches." if author.get("incomplete")
                         else "  No matching public page or repository found.")
        if author.get("incomplete"):
            lines.append("  A browser search could not complete.")
    return lines


async def follow_authors(run, papers, sources, bus, progress, browser=None):
    from ...agent.research import ResearchProgress, save_json

    candidates = select_authors(papers)
    if not candidates:
        return []
    errors = []
    error_path = run.directory / "errors.json"

    def record_error(kind, provider, exc, **details):
        errors.append({"stage": "author_followup", "specialist": kind, "provider": provider,
                       "status": "failed", "error_type": getattr(exc, "error_type", "provider"),
                       "message": str(exc), "retryable": bool(getattr(exc, "retryable", False)),
                       **details, "timestamp": utc_now()})
        save_json(error_path, errors)
    bus.record(ResearchMessage("research.authors.selected", {"authors": candidates}, "author-follow-up"))
    progress(ResearchProgress(f"Selected {len(candidates)} authors for browser research.", "planning"))
    executable = shutil.which("ego-browser")
    if browser is None and executable is None:
        progress("Author follow-up unavailable. Ego Lite was not found.")
        return load_author_results(run)
    known = {row["key"]: row for row in load_author_results(run)}
    discovery_method = "ego-browser"
    pending = [candidate for candidate in candidates if candidate["key"] not in known
               or known[candidate["key"]]["paper_url"] != candidate["paper_url"]
               or known[candidate["key"]].get("related_paper_urls") != candidate["related_paper_urls"]
               or not known[candidate["key"]].get("profile_checked")
               or known[candidate["key"]].get("discovery_method", "ego-browser") != discovery_method
               or known[candidate["key"]].get("incomplete")]
    if not pending:
        return list(known.values())

    async def search(kind, selected):
        await bus.publish_inbound(ResearchMessage("research.author.search", {
            "specialist": kind, "authors": selected, "topic": run.subject,
        }, "author-follow-up"))
        assignment = await bus.consume_inbound()
        progress(ResearchProgress(f"Assigned {kind} search for {len(selected)} authors.", "assignment"))
        discovery_incomplete = False
        try:
            run_browser = browser or search_browser
            args = (executable, assignment.payload["specialist"], assignment.payload["topic"],
                    assignment.payload["authors"])
            response = await run_browser(*args)
        except (OSError, RuntimeError, ValueError, TimeoutError, WebSearchError) as exc:
            record_error(kind, getattr(exc, "provider", "ego-browser"), exc)
            progress(f"{kind.capitalize()} search failed: {exc}")
            bus.record(ResearchMessage(f"research.{kind}.result", {"status": "failed", "error": str(exc)}, "author-follow-up"))
            return [], True
        matches = response["matches"] if isinstance(response, dict) else response
        blocked = response["blocked"] if isinstance(response, dict) else []
        if blocked:
            progress(f"{kind.capitalize()} search was limited by a browser challenge from {', '.join(blocked)}.")
        bus.record(ResearchMessage(f"research.{kind}.result", {"matches": [
            {key: value for key, value in row.items() if key != "body"} for row in matches
        ], "blocked": blocked, "discovery": discovery_method,
            "discovery_incomplete": discovery_incomplete}, "author-follow-up"))
        progress(f"{kind.capitalize()} search found {len(matches)} matching public pages.")
        return matches, bool(blocked) or discovery_incomplete

    blogs, blogs_incomplete = await search("blog", pending)
    for candidate in pending:
        prior_matches = known.get(candidate["key"], {}).get("matches", [])
        candidate["homepages"] = list(dict.fromkeys([
            *[row["url"] for row in blogs if row["candidate_key"] == candidate["key"] and row["kind"] == "homepage"],
            *[row["url"] for row in prior_matches if row["kind"] == "homepage"],
        ]))[:3]
    repositories, repos_incomplete = await search("repository", pending)
    found_urls = {source.url.rstrip("/").casefold() for source in sources}
    for candidate in pending:
        previous = known.get(candidate["key"], {})
        matches = {row["url"]: row for row in previous.get("matches", [])
                   if previous.get("paper_url") == candidate["paper_url"]}
        for row in blogs + repositories:
            if row["candidate_key"] != candidate["key"]:
                continue
            url, title, kind = row["url"], row["title"], row["kind"]
            matches[url] = {"url": url, "title": title, "kind": kind, "match": row["match"],
                            "bio": row.get("bio", [])}
            if kind == "homepage" or url.rstrip("/").casefold() in found_urls:
                continue
            path = f"sources/{hashlib.sha256(url.encode()).hexdigest()[:16]}.md"
            (run.directory / path).write_text(
                f"# {title}\n\nSource: {url}\n\nRelated paper: {row['paper']}\n\n"
                f"Match: {row['match']}\n\n{row['body']}\n", encoding="utf-8",
            )
            sources.append(SourceRecord(title, url, kind, path, utc_now(), "downloaded"))
            found_urls.add(url.rstrip("/").casefold())
        known[candidate["key"]] = {**candidate, "matches": list(matches.values()), "profile_checked": True,
                                   "discovery_method": discovery_method,
                                   "incomplete": blogs_incomplete or repos_incomplete}
    authors = list(known.values())
    save_json(run.directory / "sources" / "relevant-authors.json", authors)
    if errors:
        save_json(error_path, errors)
    return authors
