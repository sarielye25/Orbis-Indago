# Research system boundaries

`base` contains shared data contracts. `bus` owns message transport. `providers`
owns model adapters and retry policy. `agent` and `subagents` contain domain
orchestration. `tui` owns terminal presentation.

`research_system.api.boundaries` records the dependency rules that have been
agreed for the codebase. It is an architecture artifact, rather than a runtime
facade. Provider and bus APIs remain embedded in their owning modules.

The import verifier in `scripts/check_imports.py` enforces the lowest-level
dependency rules. It catches forbidden source dependencies, but it does not
prove runtime behavior or compatibility. Tests cover those properties.
