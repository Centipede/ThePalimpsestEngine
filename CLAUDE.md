# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Status

**Status (December 2026): Active Frontend Development, plus the beginning of the backend migration.**

The project has transitioned from the planning phase into active development of the frontend. We are building the public version of The Palimpsest Engine by migrating and refining features from a prior experimental test project.

## Architectural Decision: Backend Migration (supersedes the "Backend Lock")

The backend is being migrated **into** this repository, in small steps. The earlier "Backend Lock" — which treated the backend as permanently external and off-limits — no longer applies.

**Read `Documentation/Planning/BackendMigration.md` before touching anything under `Apps/Palimpsest`.** It is the approved plan, and it records decisions, traps and verification steps that are expensive to rediscover.

1.  **Frontend:** **Vue.js** in `Apps/Palimpsest-Web`. It is in daily production use by one person, so every change must leave it working and be revertible in one line.
2.  **Backend:** A new Django project in `Apps/Palimpsest` — project package `service`, apps `vault` (library) and `study`. PostgreSQL via the `pgvector` image; nginx serves the Vue build.
3.  **The old backend still exists** as a separate, private project, and it keeps running. Its code is not in this repository, and **its filesystem path and hostname must never be written into this repository** — use `<old-host>` placeholders.
4.  **Goal:** Migrate only what current frontend functionality needs. Do not copy models, admin machinery or import/export beyond what the task at hand actually requires.

## Guidance for Claude

-   **Consult Planning Documents:** Before proposing or implementing features, read the documents in `Documentation/Planning/`. These reflect deliberate architectural choices and lessons learned from the test project.
-   **Two codebases, one repository:** Frontend work belongs in `Apps/Palimpsest-Web`, backend work in `Apps/Palimpsest`. Say which one you are in, and do not change both to solve one problem unless the migration plan calls for it.
-   **API Integration:** The canonical scheme is `/api/vault/...` and `/api/study/...`, with no version segment. The frontend still sends the older `/testbooks/api/v1/...` and `/teststudy/api/v1/...` paths, which the proxy rewrites during the migration — see the migration document before changing any URL. Never put a backend URL in a component; add it to the matching `src/api/*.ts` module.
-   **The dependency arrow points one way:** `study` may depend on `vault`; `vault` must never import `study` at module level. The old backend had a foreign key from a library table into a reader's table, and that entangled the two apps at the schema level. The only crossing is `Apps/Palimpsest/server/vault/studyrefs.py`, which imports inside the call. Adding `SearchBlock.of_qa` back was considered and declined in December 2026 — see section 13 of the migration document before proposing it again.
-   **A generating tool swallows `Exception` on purpose, so a control signal must not be one:** everything in `vault/tools/generating/` wraps its model call in `except Exception`, turning a provider failure into a retryable message rather than a crash — `Outcome.DEFERRED` rests on that. So anything that must *interrupt* a model call derives from `BaseException`: `service/runner/loop.SliceTimeout` does, beside `KeyboardInterrupt`, and a new runner signal must too. Otherwise it is caught by exactly the code it exists to interrupt, and the symptom is not a crash but a quiet retry loop that spends money. Cleanup around a slice catches `BaseException` or uses `finally`, for the same reason. Section 14 of the migration document records how this was found.
-   **Maintain Flexibility:** The system favors experimentation and extension. Ensure that entity types, tools, and "observables" are configurable and not hard-coded.
-   **AetherGraph Split:** Maintain the intentional split between AetherGraph (structure reconstruction) and Palimpsest (study experience).

## Graph Methodology

Machine-processed corpus queries are expressed as a graph of operators evaluated by a machine, with typed data travelling between them — the Houdini/Nuke model, meant literally. **Read `Documentation/Planning/GraphMethodology.md` before changing anything in `Apps/Palimpsest/server/vault/tools/corpus/` or `Apps/Palimpsest-Web/src/types/corpusquery.ts`**, which are two statements of one vocabulary and must be changed together.

It is deliberately not pervasive: it covers corpus retrieval, search, and the material those prepare for LLM conversations — not the rest of the backend. When a new retrieval or search feature comes up, ask whether it should be a graph rather than deciding alone.

## Key Constraints to Carry Forward

-   **Experimentation over Optimization:** Prioritize a platform that allows for rapid iteration of tools, prompts, and workflows.
-   **Domain Agnostic:** The architecture must make it easy to introduce new axes of study (languages, historical entities, philosophical concepts, etc.) without structural changes.
-   **Component Sophistication:** Use Vue.js to support the sophisticated interaction required for deep study, which server-rendered templates could not provide.

## PR procedure

- Each week (Monday-Friday) the planners and testers branch off from 'main' into a planning branch. This is the "planning branch". Some coding will also take place, but mostly research and adjustments. Unit testing as well. Comments are added to a planning github issue that goes with the branch.
- Each weekend (Saturday-Sunday) is where the actual development happens. First order of business is to wrap up the planning branch.
- When the weekend finishes, the result is squash merged into the main branch.
- Copy PR description into the squash commit.
- A PR for a branch named `planning/week-xx` must have a title that begins with `Planning week XX - `, followed by the rest of the title. So the branch `planning/week-52` gets `Planning week 52 - Section summaries and the runner plan`.
- The PR message must look like:

```
[Briefly, what is accomplished with this PR? Example:]
Adding a deeper exploration level below each entity in the categorised entity lists.

Summary

[List of items that has taken place during the branch. Example:]
* Adds a collapsible box below the entity (collapsed on reload, non-persistent)
* Requests from the backend a json body for the expanded entit
* Displays the key information from the server. If the user further expands sub elements, displays them too. 

Test plan

[Lists of instructions for a human tester. Must contain the markdown-friendly [ ] checkbox container. Example:]
* [ ] Open a section in a book containing entities. The list should be brief and condensed
* [ ] Click on a name, a box should open up below the name which shows mentions
* [ ] Click on a mention, it should expand with a quote and a link to the paragraph containing it
```

Unlike other projects, we run development and testing staggered. The developers simply merge in the PR and copies the description into the squash commit. 
The testers will later come back to the PR (now closed) and perform all the instructions in the test plan. If any fails, they will give feedback in the planning github issue.