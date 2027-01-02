# Research planning

Indago plans research around evidence coverage. A run has specialist tasks for discovery and evidence lanes that describe what the final answer must establish.

Each lane has a question, required source types, status, collected sources, and known gaps. A lane is complete when its required evidence exists. A lane can be unresolved when the system searched its assigned sources and found no public evidence.

## Planning method

1. Preserve named entities and technical terms from the request.
2. Create separate lanes for each target system and each architectural question.
3. Search independent lanes concurrently where the available specialists allow it.
4. Record accepted sources against their lanes.
5. Run a gap check after the first search round.
6. Launch bounded follow-ups only for lanes that remain incomplete.
7. Stop when required evidence is present, repeated searches return duplicates, or the system records that public evidence is unavailable.

## Source quality

Prefer original papers, official company material, project documentation, and repositories maintained by the project authors. Use indexes such as OpenAlex for discovery and metadata. Mark claims from reviews and secondary reporting as context.

## Exclusions

When a request uses an overloaded term, record exclusions in the plan. For humanoid dual-system research, exclude unrelated dual-arm manipulation, bimanual control, biological dual-control theory, and other uses of “dual” unless the user asks for them.

## Run artifact

The executable plan is saved as `memory/plan.json`. Its `lanes` array is the reviewable record of coverage and gaps for that run. The Markdown file documents the method and can evolve without changing the artifact format.
