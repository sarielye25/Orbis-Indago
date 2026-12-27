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

Start the terminal research workflow. Running `research-system` without a subcommand opens the same interface.

```powershell
research-system tui
```

The terminal displays the research-system logo, asks for a subject and optional starting URL, creates a run, and opens questioning in the same terminal.

Each session has a fixed feature label and a serious title. The default title follows the form `A research about <topic>`. The terminal lets you choose `research` or `chat` and edit the proposed title before the session starts. Session metadata is stored in `session.json` inside the run folder.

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

The Open Deep Research adapter expects `OPEN_DEEP_RESEARCH_COMMAND` to point to a command that accepts the subject and prints JSON containing source objects with `title` and `url` fields. The adapter is deliberately separate from source downloading and run storage.

The setup script clones the upstream LangChain Open Deep Research integration under `integrations/open_deep_research` and creates its separate environment. Set it up once with:

```powershell
.\scripts\setup-open-deep-research.ps1
```

After adding model and search credentials to `integrations/open_deep_research/.env`, start its local LangGraph service with:

```powershell
.\scripts\start-open-deep-research.ps1
```

The service listens on `http://127.0.0.1:2024`. The core harness can use its LangGraph adapter without taking ownership of the upstream project's dependency environment.

Run a gathering session through the service with:

```powershell
research-system gather "reinforcement learning in robotics" --deep-research-api
```

This saves the generated report in the run's `derived/` folder, extracts URLs from the report for provenance collection, and leaves the original run available for PaperQA questioning.

## Current boundary

The application owns run folders, manifests, source preservation, and questioning. Orca can launch the CLI conversation. The future testing application will read finalized research runs and write experiment records in its own workspace area.
