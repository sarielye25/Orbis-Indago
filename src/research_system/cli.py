from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path

from .deep_research import LangGraphOpenDeepResearch, OpenDeepResearchAdapter
from .models import SourceRecord, utc_now
from .providers import configured_model
from .retrieval import PaperQARetriever, retrieve
from .search import search_web
from .sources import fetch_source
from .workspace import Workspace, safe_filename


LOGO = (
    "  ____  _____ ____  _____    _    ____   ____ _   _ ",
    " |  _ \\| ____/ ___|| ____|  / \\  / ___| / ___| |_|[0m",
    " | |_) |  _| \\___ \\|  _|   / _ \\| |  _| | |   | | |",
    " |  _ <| |___ ___) | |___  / ___ \\ |_| | |_| | |_|",
    " |_| \\_\\_____|____/|_____|/_/   \\_\\____|\\____|___|",
)


def _print_logo() -> None:
    print("\n".join(LOGO))
    print("Research loop · gather evidence, then ask grounded questions\n")


def _workspace(path: str | None) -> Workspace:
    if path:
        return Workspace(Path(path))
    configured = os.getenv("ORBIS_WORKSPACE")
    default = Path(configured) if configured else Path.cwd().parent / "orbis-workspace"
    return Workspace(default)


def gather(args: argparse.Namespace) -> int:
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


def chat(args: argparse.Namespace) -> int:
    workspace = _workspace(args.workspace)
    run = workspace.get_run(args.run_id)
    model = configured_model()
    paperqa = None
    context = workspace.read_context(run)
    messages = context.get("messages", [])
    if args.paperqa:
        try:
            paperqa = PaperQARetriever(run.directory)
        except RuntimeError as exc:
            print(f"PaperQA unavailable: {exc}")
    print(f"Research run: {run.run_id}")
    print(f"Session: {run.title}")
    print("Type 'exit' to leave.")
    while True:
        try:
            question = input("question> ").strip()
        except EOFError:
            break
        if question.lower() in {"exit", "quit"}:
            break
        messages.append({"role": "user", "content": question, "created_at": utc_now()})
        if paperqa:
            try:
                prior = "\n".join(f"{item['role']}: {item['content']}" for item in messages[-6:-1])
                result = paperqa.ask(f"Research subject: {run.subject}\nPrior conversation:\n{prior}\n\nQuestion: {question}")
                print(result.text)
                messages.append({"role": "assistant", "kind": "derived_thinking", "content": result.text, "references": result.references, "unresolved_references": result.unresolved_references, "created_at": utc_now()})
            except Exception as exc:
                print(f"PaperQA error: {exc}")
                messages.append({"role": "system", "content": f"PaperQA error: {exc}", "created_at": utc_now()})
            workspace.write_context(run, messages)
            continue
        matches = retrieve(run.directory, question)
        if not matches:
            print("No indexed Markdown source supports this question yet.")
            messages.append({"role": "system", "content": "No indexed source supports this question.", "created_at": utc_now()})
            workspace.write_context(run, messages)
            continue
        evidence = "\n\n".join(f"[{source.local_path}]\n{text[:5000]}" for source, text in matches)
        references = [source.local_path for source, _ in matches]
        prior = "\n".join(f"{item['role']}: {item['content']}" for item in messages[-6:-1])
        prompt = f"Answer using only the evidence and cite filenames.\nResearch subject: {run.subject}\nPrior conversation:\n{prior}\nQuestion: {question}\nEvidence:\n{evidence}"
        if model:
            try:
                answer = model.complete(prompt)
            except Exception as exc:
                print(f"LLM provider error: {exc}")
                answer = evidence
        else:
            answer = evidence
        print(answer)
        messages.append({"role": "assistant", "kind": "derived_thinking", "content": answer, "references": references, "created_at": utc_now()})
        workspace.write_context(run, messages)
    return 0


def tui(args: argparse.Namespace) -> int:
    """Start the terminal-first research conversation."""
    _print_logo()
    print("Enter a research subject. Type 'quit' before creating a run to leave.")
    subject = input("subject> ").strip()
    if not subject or subject.lower() in {"quit", "exit"}:
        return 0
    seed = input("starting URL (optional)> ").strip()
    feature = input("feature [research/chat]> ").strip().lower() or "research"
    if feature not in Workspace.FEATURES:
        print(f"Unknown feature '{feature}'. Using research.")
        feature = "research"
    suggested_title = f"A {feature} about {subject}"
    title = input(f"session name [{suggested_title}]> ").strip() or suggested_title
    gather_args = argparse.Namespace(
        workspace=args.workspace,
        subject=subject,
        feature=feature,
        title=title,
        seed_url=[seed] if seed else [],
        search=False,
        deep_research=False,
        deep_research_api=False,
        limit=8,
    )
    gather(gather_args)
    workspace = _workspace(args.workspace)
    runs = sorted(workspace.runs_dir.iterdir(), key=lambda path: path.stat().st_mtime, reverse=True)
    if not runs:
        print("No research run was created.")
        return 1
    run_id = runs[0].name
    print(f"\nRun created: {run_id}")
    print("Ask questions about the collected material. Type 'exit' to leave.\n")
    return chat(argparse.Namespace(workspace=args.workspace, run_id=run_id, paperqa=False))


def main() -> int:
    parser = argparse.ArgumentParser(prog="research-system")
    parser.add_argument("--workspace")
    commands = parser.add_subparsers(dest="command")
    tui_parser = commands.add_parser("tui", help="start the terminal research workflow")
    tui_parser.set_defaults(handler=tui)
    gather_parser = commands.add_parser("gather")
    gather_parser.add_argument("subject")
    gather_parser.add_argument("--feature", choices=Workspace.FEATURES, default="research")
    gather_parser.add_argument("--title")
    gather_parser.add_argument("--seed-url", action="append", default=[])
    gather_parser.add_argument("--search", action="store_true")
    gather_parser.add_argument("--deep-research", action="store_true")
    gather_parser.add_argument("--deep-research-api", action="store_true")
    gather_parser.add_argument("--limit", type=int, default=8)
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
