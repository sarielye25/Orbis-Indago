# Research System

This repository is **Orbis Indago**, the information-gathering application in the Orbis product series.

The repository contains source code, tests, documentation, and setup scripts. Runtime research data lives outside the repository by default in `../orbis-workspace`. Set `ORBIS_WORKSPACE` or pass `--workspace` when you want to use another location.

## Local setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
```

Install PaperQA support when you want to use its retriever.

```powershell
python -m pip install -e ".[paperqa]"
```

## Commands

Indago defaults to CCMirror using the streaming Responses API. It can use the CCMirror model and key variable from the active Codex configuration. Set `CCMIRROR_API_KEY` in your environment if you keep that credential separate.

To select another OpenAI-compatible provider, set `LLM_BASE_URL` to its API base or full endpoint, `LLM_MODEL` to its model name, and `LLM_API_KEY` to its credential. `LLM_API` accepts `responses` or `chat_completions`. Indago also recognizes `OPENAI_BASE_URL` and `OPENAI_API_KEY`. Restart the terminal UI after changing these settings.

Start the terminal research workflow. Running `research-system` without a subcommand opens the same interface.

```powershell
research-system tui
```

In an interactive terminal, Indago opens a full-screen interface with a composer pinned to the bottom. Type `/` for commands, navigate with the arrow keys, and press Enter to submit. Page Up and Page Down scroll the transcript. Ctrl+C exits. Include starting URLs directly in your research request.

Use `/history` to browse saved sessions by age. Esc closes a supplementary view and returns to the chat. From an idle chat, Esc returns home. During a catalog search, Esc interrupts the search. The transcript shows live search steps, elapsed time, and the final counts of saved papers, repositories, and other sources. Use `/sources` for the full list.

Each session uses the research feature and has a serious title. The default title follows the form `A research about <topic>`. Session metadata is stored in `session.json` inside the run folder.

After collection, ask a question or request more research in the same prompt. With a configured model, the lead researcher can discuss the plan, search, ask the questioning agent, or combine search and questioning in one turn. Use `/search <request>` or `/question <question>` to choose explicitly. Follow-up searches add evidence to the current session. Use `/sources` to inspect saved records and `/session` to see the current session.

The questioning specialist builds a fresh context from the saved conversation and source inventory on each call. It can retrieve passages and cite saved sources. With `--paperqa`, it can also call the optional PaperQA adapter. If the model is unavailable, Indago shows a short list of sources you can open.

Run a catalog search with the optional diagnostic trace, then explore a follow-up direction in a linked run.

```powershell
research-system gather "Dreamer V3" --trace-agents
research-system gather "uncertainty estimation and exploration" --from-run <run-id> --trace-agents
```

Indago searches arXiv, GitHub, OpenAlex, and Nature Portfolio metadata through Crossref. The exact-title lookup races equivalent searches. Related work and GitHub results are collected separately. Inspect `memory/plan.json`, `memory/context.json`, and `derived/research-report.md` in the run folder. With tracing enabled, `derived/agent-communication.md` shows the dispatches, results, and reasons for accepting, cancelling, or continuing work.

OpenAlex searches can use a free personal API key to get a separate quota. Get a key from [OpenAlex account settings](https://openalex.org/settings/api), then set `OPENALEX_API_KEY` in the shell that launches Indago:

```powershell
$env:OPENALEX_API_KEY = 'your-key'
research-system tui
```

The catalog corpus contains available abstracts and repository descriptions. Use a starting URL to save a public page or PDF. Questioning retrieves passages from the saved corpus and can use a configured model to summarize them. SJTU authentication and subscription full-text access are deferred.

With `ego-browser` on your PATH, Indago follows the first and corresponding authors of up to three selected papers, with a maximum of five authors per search batch. It browses public project pages, research sites, and GitHub for linked material. Open-access PDFs, relevant write-ups, and repository records are saved in the run's `sources` directory. `/sources` and the research report end with the authors searched and the links found for each one.

Set `TAVILY_API_KEY` in the shell that launches Indago to use Tavily for discovering author homepages, write-ups, and repositories. Ego Lite opens and verifies the candidate pages. With no key, Indago uses its existing browser search. If a configured Tavily search fails, Indago checks known links and marks the follow-up incomplete. Search adapters live in `src/research_system/web_search.py`.

Create a research run from a starting URL.

```powershell
research-system gather "replacing neural networks with code" --seed-url "https://trinkle23897.github.io/beating-neural-nets/#en"
```

Open a terminal conversation over the run.

```powershell
research-system chat <run-id>
```

Use PaperQA2 for the conversation when the optional dependency and model credentials are configured.

```powershell
research-system chat <run-id> --paperqa
```

## Optional Open Deep Research backend

The setup script clones the upstream LangChain Open Deep Research integration under `integrations/open_deep_research` and creates its separate environment. Set it up once with:

```powershell
.\scripts\setup-open-deep-research.ps1
```

After adding model and search credentials to `integrations/open_deep_research/.env`, start its local LangGraph service with:

```powershell
.\scripts\start-open-deep-research.ps1
```

The service listens on `http://127.0.0.1:2024`. The core harness can use its LangGraph adapter without taking ownership of the upstream project's dependency environment.

Run a deep-research session through the service with:

```powershell
research-system gather "reinforcement learning in robotics" --deep-research-api
```

This saves the generated report in the run's `derived/` folder, extracts URLs from the report for provenance collection, and leaves the original run available for PaperQA questioning.

## Current boundary

The application owns run folders, manifests, source preservation, and questioning. Orca can launch the CLI conversation. The future testing application will read finalized research runs and write experiment records in its own workspace area.
