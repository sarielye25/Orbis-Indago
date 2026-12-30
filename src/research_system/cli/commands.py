from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

from ..subagents.deep_research import LangGraphOpenDeepResearch, OpenDeepResearchAdapter
from ..base.models import SourceRecord, utc_now
from ..providers import configured_model
from ..session.conversation import Conversation
from ..agent.research import collect
from ..subagents.tools.search import search_web
from ..subagents.tools.sources import fetch_source
from ..workspace import Workspace


def _workspace(path: str | None) -> Workspace:
    if path:
        return Workspace(Path(path))
    configured = os.getenv("ORBIS_WORKSPACE")
    default = Path(configured) if configured else Path.cwd().parent / "orbis-workspace"
    return Workspace(default)


def gather(args: argparse.Namespace) -> int:
    if not any(getattr(args, flag, False) for flag in ("search", "deep_research", "deep_research_api")):
        workspace = _workspace(args.workspace)
        parent = workspace.get_run(args.from_run) if getattr(args, "from_run", None) else None
        run = workspace.create_run(args.subject, getattr(args, "feature", "research"), getattr(args, "title", None))
        status = asyncio.run(collect(
            workspace, run, limit=args.limit, trace=getattr(args, "trace_agents", False), parent=parent,
            seed_urls=args.seed_url,
        ))
        print(json.dumps({"session_id": run.run_id, "path": str(run.directory), "status": status}))
        return int(status == "failed")
    workspace = _workspace(args.workspace)
    run = workspace.create_run(
        args.subject,
        feature=getattr(args, "feature", "research"),
        title=getattr(args, "title", None),
    )
    sources = []
    try:
        urls: list[tuple[str, str]] = [("Starting source", url) for url in args.seed_url]
        if args.search:
            urls.extend((result.title, result.url) for result in search_web(args.subject, args.limit))
        if args.deep_research:
            urls.extend((result.title, result.url) for result in OpenDeepResearchAdapter().search(args.subject))
        report_source = None
        if args.deep_research_api:
            report = LangGraphOpenDeepResearch().research(args.subject)
            report_path = run.directory / "derived" / "open-deep-research-report.md"
            report_path.write_text(report, encoding="utf-8")
            report_source = SourceRecord("Open Deep Research report", "http://127.0.0.1:2024", "research-report", str(report_path.relative_to(run.directory)), utc_now(), "downloaded")
            urls.extend(("Open Deep Research source", url) for url in sorted(set(re.findall(r"https?://[^\s)\]>]+", report))))
        sources = [fetch_source(url, run.directory, title) for title, url in urls]
        if report_source:
            sources.insert(0, report_source)
        status = "completed"
    except Exception as exc:
        status = "failed"
        (run.directory / "error.json").write_text(json.dumps({"error": str(exc)}, indent=2) + "\n", encoding="utf-8")
    workspace.write_manifest(run, sources)
    (run.directory / "search.json").write_text(json.dumps({"subject": args.subject, "feature": run.feature, "title": run.title, "seed_urls": args.seed_url, "search_enabled": args.search, "deep_research_enabled": args.deep_research, "source_count": len(sources), "status": status}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"session_id": run.run_id, "title": run.title, "path": str(run.directory)}, ensure_ascii=False))
    return 0


COMMANDS = {
    "/session": "Show the current research session",
    "/feature": "Show the active feature",
    "/sources": "List collected sources",
    "/search": "Collect more evidence in this session",
    "/question": "Ask about collected research",
    "/help": "Show commands",
    "/quit": "Exit Indago",
}


def command_help() -> str:
    return "\n".join(f"{name:12} {description}" for name, description in COMMANDS.items())


class ResearchChat:
    def __init__(self, workspace, run, use_paperqa=False):
        self.workspace = workspace
        self.run = run
        # Resolve through the package-level compatibility interface so callers
        # can replace the provider at the CLI seam in tests and integrations.
        from . import configured_model as cli_configured_model

        self.conversation = Conversation(workspace, run, cli_configured_model(), use_paperqa)
        self.messages = self.conversation.messages
        self.notice = ""

    async def turn(self, text, **options):
        return await self.conversation.turn(text, **options)

    def respond(self, question: str) -> str:
        run = self.run
        workspace = self.workspace
        command = question.lower()
        if command == "/help":
            return command_help()
        if command == "/session":
            return f"Session: {run.run_id}\nSubject: {run.subject}\nFeature: {run.feature}\nCreated: {run.created_at}"
        if command == "/feature":
            return f"Feature: {run.feature}"
        if command == "/sources":
            from ..subagents.authors.authors import author_lines, load_author_results

            sources = workspace.read_sources(run)
            lines = [
                f"- {source.title} [{source.source_type}] {source.local_path} ({source.status})"
                for source in sources
            ]
            authors = load_author_results(run)
            if authors:
                lines.extend(["", "Relevant authors", *author_lines(authors)])
            return "\n".join(lines) or "No sources have been collected."
        if command.startswith("/") and command.split()[0] not in {"/question", "/search"}:
            return "Unknown command. Use /help to see available commands."
        return asyncio.run(self.turn(question))


def chat(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    run = workspace.get_run(args.run_id)
    session = ResearchChat(workspace, run, args.paperqa)
    if session.notice:
        print(session.notice)
    if getattr(args, "review", False):
        report = run.directory / "derived" / "research-report.md"
        if report.exists():
            print(report.read_text(encoding="utf-8"))
    print("Ask a question or request more research. Use /search or /question to choose explicitly.")
    prompt = getattr(args, "prompt_reader", input)
    try:
        while True:
            question = prompt("> ").strip()
            if question.lower() in {"exit", "quit", "/quit", "/exit"}:
                break
            if question.lower() in {"/question", "/search"}:
                body = prompt("> ").strip()
                if not body:
                    continue
                question = f"{question} {body}"
            if question:
                print(session.respond(question))
    except (EOFError, KeyboardInterrupt):
        pass
    return 0


def tui(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    if sys.stdin.isatty() and sys.stdout.isatty():
        from ..tui import ResearchTerminal

        return ResearchTerminal(
            workspace, trace=getattr(args, "trace_agents", False),
            use_paperqa=getattr(args, "paperqa", False),
        ).run()

    try:
        while True:
            subject = input("> ").strip()
            if not subject or subject.lower() in {"quit", "exit", "/quit", "/exit"}:
                return 0
            if not subject.startswith("/"):
                break
            print(command_help() if subject.lower() == "/help" else "Start a research session first.")
        run = workspace.create_run(subject)
        session = ResearchChat(workspace, run, getattr(args, "paperqa", False))
        session.conversation.trace = getattr(args, "trace_agents", False)
        print(asyncio.run(session.turn(subject, initial=True, progress=print)))
        return chat(argparse.Namespace(
            workspace=str(workspace.root), run_id=run.run_id,
            paperqa=getattr(args, "paperqa", False),
        ))
    except (EOFError, KeyboardInterrupt):
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="research-system")
    parser.add_argument("--workspace")
    commands = parser.add_subparsers(dest="command")
    tui_parser = commands.add_parser("tui", help="start the terminal research workflow")
    tui_parser.add_argument("--trace-agents", action="store_true")
    tui_parser.add_argument("--paperqa", action="store_true")
    tui_parser.set_defaults(handler=tui)
    gather_parser = commands.add_parser("gather")
    gather_parser.add_argument("subject")
    gather_parser.add_argument("--feature", choices=Workspace.FEATURES, default="research")
    gather_parser.add_argument("--title")
    gather_parser.add_argument("--seed-url", action="append", default=[])
    gather_parser.add_argument("--limit", type=int, default=8)
    gather_parser.add_argument("--trace-agents", action="store_true")
    gather_parser.add_argument("--from-run", help="Create a research iteration linked to a previous run")
    gather_parser.add_argument("--deep-research-api", action="store_true", help="Use the local LangGraph service")
    gather_parser.set_defaults(handler=gather)
    chat_parser = commands.add_parser("chat")
    chat_parser.add_argument("run_id")
    chat_parser.add_argument("--paperqa", action="store_true")
    chat_parser.set_defaults(handler=chat)
    args = parser.parse_args()
    if not args.command:
        args = argparse.Namespace(workspace=args.workspace)
        return tui(args)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
