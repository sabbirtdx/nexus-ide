# Conflict Reconciliation Plan: main vs local-foundation (and feat/frontend-foundation)

The two parallel Git histories share base commit `28443f3` (main). `main`
contains only LICENSE/README/assets/docs; `local-foundation` and
`feat/frontend-foundation` both add `frontend/` and `runtime/` with
parallel implementations of the same product. A blind merge produces
content conflicts in 15 files. This plan records the intended,
file-by-file reconciliation strategy. It intentionally does NOT merge
anything: the branches remain separate pending owner decision.

## Conflict inventory (15 files)

| # | File | Conflict nature | Recommended resolution |
|---|---|---|---|
| 1 | MASTER-PLAN.md | Both arcs edited status/counts | Keep the union of status claims; adopt the later verified counts (113 backend tests, 59 frontend tests, 2279 build modules) and the Phase 3/4 feature notes. |
| 2 | frontend/src/App.tsx | Route registration differs (task/terminal routes vs proposals/router/security/workflows routes) | Union all routes; lazy-load every page component (DiffPage added for the standalone diff viewer). |
| 3 | frontend/src/pages/Agents/AgentsPage.tsx | Both arcs render agent data differently | Merge: union of agent list/run views; keep the version with richer run detail and action buttons. |
| 4 | frontend/src/pages/Terminal/TerminalPage.tsx | Terminal execution vs interactive shell/live streaming claims | Keep the implemented (approval-gated execute, status probe) behavior; keep the honest "not implemented" notes for streaming/interactive shell. |
| 5 | frontend/src/styles.css | Both arcs added editor/workspace styles | Union all style rules; keep the later, more complete versions (editor tabs, find/replace, gutter, diff view). |
| 6 | runtime/README.md | Both arcs documented different feature sets/counts | Union the documentation; adopt verified counts (113 tests, 59 frontend, 2279 modules) and note blockers (terminal sandbox, Playwright). |
| 7 | runtime/app/api/routes.py | Capability matrix differs (duplicate capability entries, different details) | Union the capability entries; adopt the verified states and the latest detail text (workspace: import, diff, line numbers; terminal: BLOCKED ON THIS HOST here). |
| 8 | runtime/app/main.py | Router import/include sets differ (tasks.* vs proposals/router/security/workflows/tools/usage modules) | Union all imports and include all routers; rename colliding aliases (e.g. `proposals_router` for app.tasks.proposal_routes vs app.proposals.routes) to avoid shadowing. |
| 9 | runtime/app/providers/__init__.py | Both arcs list different provider modules | Union the module imports. |
| 10 | runtime/app/providers/ollama.py | Both arcs implement Ollama differently (HTTP client functions vs BaseAdapter subclass) | Union: keep the HTTP-client implementation (used by the Ollama REST endpoints) and add the `OllamaAdapter(BaseAdapter)` subclass. |
| 11 | runtime/app/providers/openai_compatible.py | Same pattern as ollama.py | Union: keep the HTTP-client implementation and add the `OpenAICompatibleAdapter(BaseAdapter)` subclass. |
| 12 | runtime/app/providers/routes.py | Ollama REST router vs provider config/discovery router | Merge into one module exporting a single parent `router` that includes both the Ollama sub-router and the config sub-router. |
| 13 | runtime/app/providers/schemas.py | Both arcs define different schema classes | Union: Ollama request/response models plus `ProviderUpdate`. |
| 14 | runtime/app/workspace/service.py | Both arcs extend workspace listing/write/search with different features | Union all functions; keep hash-guarded writes, approval-gated mutations, search, import, diff; avoid duplicate definitions. |
| 15 | runtime/pyproject.toml | Dependency sets differ | Union dependencies (uvicorn[standard], httpx, cryptography). |

## Process for each file

1. Extract base (`:1:`), ours (`:2:` = local-foundation side), theirs (`:3:` = feat/frontend-foundation side).
2. Resolve by semantic intent (union of functionality), not by textual preference.
3. Re-run the full backend suite and frontend suite; counts must match the documented evidence.
4. Only after all 15 files reconcile cleanly, create a merge commit on a dedicated branch
   (never blind `git merge` on `main` without this plan).
