# NEXUS IDE — Continuous Work Log

This is the append-only operational history for implementation work. Every task must add a dated entry. Do not erase older entries or rewrite a failed attempt as success. Keep status labels precise.

## Current project snapshot — 2026-12-30

- Repository: `sabbirtdx/nexus-ide`
- Active branch: `feature/capability-completion`
- Branch HEAD at snapshot: `6e50836e50256f15e060c2887e9c6a12d2123db6`
- Product: local-first React/Vite + FastAPI + SQLite AI development environment.
- Owner-approved scope: continue implementation and push to this feature branch. No merge to main, production deployment, database migration, destructive action or release without separate approval.
- Master operating instructions: `docs/NEXUS-MASTER-PROMPT.md`.

## 2026-12-30 — Gemini Free Mode routing incident

**User-visible symptom:** Chat returned: `No eligible model matched the routing policy, provider readiness, or capability requirements.`

**Local diagnostic supplied by owner:**
- Gemini provider `enabled: True`.
- `last_test_status: error`.
- 57 models discovered.
- `default_model` empty.
- `paid_opt_in: True`.
- Model pricing metadata displayed as `None`.
- Router selection with `{"task_type":"general","mode":"free"}` selected no model.
- Gemini models were rejected with `Free mode requires verified zero-cost pricing for this model.`

**Changes pushed to `feature/capability-completion`:**
- Commit `edf27090b4241eeedfe86192cd05ef2772a957d5`: updated Gemini free-model ID classification in `runtime/app/providers/models.py`.
- Commit `6e50836e50256f15e060c2887e9c6a12d2123db6`: updated regression coverage in `runtime/tests/test_usage_router_providers.py`.

**Verification status at time of writing:**
- GitHub Actions run `52724231041` for the first commit was `in_progress`.
- GitHub Actions run `52724257921` for the test commit was `pending`.
- These results must be refreshed before claiming CI success.
- The owner has not yet confirmed pulling these commits or a successful real Gemini chat request after the changes.
- Provider health remains unresolved because local status was `error`. Pricing allowlist membership must be checked against current authoritative provider pricing/terms; do not widen the list based on assumptions.

**Next actions:**
1. Refresh CI for both commits; inspect failures if any.
2. Re-audit Gemini adapter, provider service/test status persistence, model metadata and router eligibility.
3. Verify the actual Gemini model IDs and free-tier pricing/conditions from current official Google documentation.
4. Test connection, list models and a minimal generate-content request independently; sanitize errors and never print API key.
5. Verify router selects a verified-free model in Free mode and blocks paid/unknown models.
6. Update this log with exact results and a new commit if code changes.

## 2026-12-30 — Termux restart and port 5173 issue

**Observed:**
- `bash scripts/start-local.sh` reported: `127.0.0.1:5173 is already in use; no service was started.`
- `ps -A | grep -E 'vite|uvicorn|start-local'` returned no output.
- `ss` was not installed; Termux suggested `pkg install iproute2`.
- No confirmed PID or process owner has been collected yet.
- Earlier, the owner installed Termux package updates and Python runtime dev dependencies.
- `python -m pytest tests/test_preview_cgroup.py -v`: **12 passed, 1 skipped**. The skipped opt-in test requires a delegated disposable cgroup; Android cgroup controller files were permission denied/unavailable. This does not prove live preview cgroup enforcement on Termux.
- `libc.so` was found and `linkat` was available.

**Current status:** Restart is not verified. Do not advise `pkill -f node`, `killall`, or broad process termination. Inspect startup/stop scripts and use PID/process identity plus port ownership. If Termux lacks tools, install `iproute2` or `lsof`, then identify the exact listener before stopping it.

**Next actions:**
1. Read `scripts/start-local.sh`, `scripts/stop-local.sh` and related PID/log helpers.
2. Diagnose whether port check is a stale PID, IPv6/IPv4 listener, permission-hidden process, or unrelated service.
3. Improve safe stop/restart and actionable diagnostics with regression tests.
4. Verify on the owner's Termux after a fresh pull; record actual output and local URLs.

## Ongoing task-entry template

Copy this section for every new task and fill all fields:

### YYYY-MM-DD — [Task title]

- **Request / symptom:**
- **Read-only audit:** files, routes, tests, recent commits inspected.
- **Plan / acceptance criteria:**
- **Implementation:** files changed and behaviour changed.
- **Security / compatibility review:**
- **Tests run:** exact commands and pass/fail/skip counts.
- **CI:** run URL, final status and relevant jobs.
- **Commit(s):** SHA and message; branch.
- **Live verification:** provider/device/account test evidence, or explicitly not tested.
- **Remaining gaps / risks:**
- **Next action:**


## 2026-12-30 — Master prompt and continuous work-log created

- Added `docs/NEXUS-MASTER-PROMPT.md` as the canonical project handoff and AI-agent operating contract. It records the product vision, architecture, Free/Pro and paid-model approval policy, coordinated-agent requirements, integrations/deployment safety, branch permissions, security rules, current known gaps, task order and definition of done.
- Added `docs/WORK-LOG.md` as the append-only task history with the current Gemini and Termux incidents plus a required per-task entry template.
- Updated the README navigation to link both documents.
- Commits: `fc8ae54e5c4a71af12baec11506217c74958ff78` (master prompt), `6b0052990122a57a5b346cbb3064a4b5c0d38853` (work log), `7f5e662d816c9ca7d328e8c8b73e4b07c6f079ee` (README links). Branch: `feature/capability-completion`.
- GitHub Actions for the master-prompt commit was cancelled after a newer push; work-log commit CI was queued at last check. Refresh the latest run before claiming CI success. Documentation changes do not resolve the failing Gemini tests below.

## 2026-12-30 — Gemini regression CI failure found

- Latest completed test run for commit `6e50836e50256f15e060c2887e9c6a12d2123db6`: [run #52724257921](https://github.com/sabbirtdx/nexus-ide/actions/runs/52724257921) failed in **Local runtime tests**.
- Result: **311 passed, 2 failed, 11 skipped**. Frontend typecheck/build, Windows ACL tests and local setup smoke passed; browser E2E and portable bundle were skipped because the runtime job failed.
- Both failures are in `runtime/tests/test_usage_router_providers.py`: the test's expected-free and expected-not-free model fixtures were inconsistent after the allowlist edit. Specifically, `gemini-2.5-flash` was mistakenly present in the test's negative list, while the selection fixture still used `gemini-3.8-flash`, which is not in the allowlist.
- This means the Gemini fix is **not verified and must not be called complete**. Correct the regression test to use the same intended supported model IDs, then rerun CI. Do not expand the Free allowlist without current authoritative Google pricing/eligibility verification.
- CI run for the latest work-log/README commits must also be refreshed. The actual Gemini provider health/generation issue and Termux restart remain unverified.


## 2026-12-30 — Chat and provider full-scan started; Gemini router regression corrected

- Audited the chat API routes, chat persistence/streaming service, frontend chat composer/SSE client, provider configuration service, Gemini adapter, provider model metadata, router policy, and routed invocation/fallback logic.
- Confirmed chat uses `POST /api/v1/chats/{id}/messages/stream`; the UI consumes SSE events and reloads persisted messages after completion. This is source-level confirmation, not a live end-to-end provider test.
- Found two inconsistent Gemini regression-test fixtures: `gemini-2.5-flash` was simultaneously listed as verified-free and expected-not-free; the positive routing fixture used `gemini-3.8-flash`, which is not in the explicit verified-free allowlist. Updated the tests to use the verified allowlist model `gemini-2.5-flash` consistently and removed the contradictory negative assertion.
- Commit: `128448205fab8f1b03a83c8d8b97db4663682968` on `feature/capability-completion`.
- Next verification: wait for GitHub Actions on this commit. Then continue with a focused mocked Gemini stream/chat integration test and review UI error visibility and router selection. Real Gemini generation still requires testing against the user's configured API key/runtime; do not claim it is fixed from mocked CI alone.
- Provider connection status is a discovery/list-models health check, not proof that a generation request succeeds. The audit will explicitly test both connection and actual chat completion.

## 2026-12-30 — Provider health, paid-risk policy, Termux rename, and OpenCode ACP

- **Request / symptom:** Complete the authorized NEXUS IDE provider and local coding-agent work: verified Gemini Free routing and real chat health, OpenRouter/compatible provider diagnostics, correct paid/unknown pricing approval policy, OpenCode ACP local coding-agent integration through the official protocol, and Termux compatibility.
- **Read-only audit:** Inspected provider specs/service/models/adapters/runtime, router policy, Gemini adapter, OpenAI-compatible pricing parsing, approvals and proposals services, workspace secure filesystem, agent runner/routes, frontend Models and Agents pages, existing provider tests, live local provider records, and current official Gemini pricing/model docs.
- **Findings:** The current Gemini allowlist contains deprecated/missing IDs and omits currently documented free-tier text models; stored Gemini model records carry `pricing: null`, so Free Mode rejects every model. `gemini-2.5-flash` returns HTTP 404 for new users. OpenAI-compatible pricing parsing defaults missing values to zero and negative sentinel prices can bypass paid approval because paid authorization only checks positive pricing. Backend baseline failures: stale Gemini fixture, plus Termux workspace rename `PermissionError` because Android denies hard links and the current fallback uses `linkat(2)`, while `renameat2(RENAME_NOREPLACE)` is available and works on the same directory descriptors. Provider connection testing only exercises model discovery; no generation test or explicit distinction between discovery health and generation health is surfaced. No OpenCode ACP integration exists yet.
- **Plan / acceptance criteria:**
  1. Make secure workspace rename atomic/no-overwrite on Android using `renameat2(RENAME_NOREPLACE)` with the existing hard-link fallback; preserve symlink and conflict safeguards and cover both paths with tests.
  2. Update the Gemini free-tier allowlist only from current official pricing-table rows for general text input/output; refresh stored Gemini model pricing from the allowlist on load; update stale tests and add paid-risk regression tests.
  3. Treat only verified numeric zero pricing (or local classification) as free. Unknown, missing, negative, NaN, or positive hosted pricing must require explicit paid approval; parse OpenRouter/custom pricing conservatively and do not assume missing fields are zero.
  4. Add an explicit provider generation self-test endpoint and existing-page control that uses a safe verified-free/local model without a paid call, refuses paid/unknown models without approval, records sanitized generation status separately, and preserves discovery-only connection semantics.
  5. Implement an OpenCode ACP stdio JSON-RPC client/service/API inside the existing runtime, with executable/auth diagnostics, bounded sessions, streaming updates, cancellation/timeouts, project workspace isolation, and permission/file-write handling mapped to existing NEXUS approvals/proposals rather than bypassing them; surface it within the existing Agents experience without new pages.
  6. Run targeted and full backend/frontend tests, build, live ACP initialize/auth diagnostics, local startup checks; review diff; update docs and push to `feature/capability-completion`.
- **Implementation:** In progress.
- **Security / compatibility review:** Pending implementation.
- **Tests run:** Baseline targeted run: 24 passed, 3 failed (`test_gemini_free_tier_model_is_eligible_without_paid_opt_in`, `test_rename_uses_native_linkat_when_os_link_is_missing`, `test_rename_moves_file_with_approval_and_blocks_existing_destination`).
- **CI:** Pending new commits.
- **Commit(s):** Pending.
- **Live verification:** Not yet performed for this task.
- **Remaining gaps / risks:** Android hard links are denied by the environment; preserve no-overwrite semantics with a tested atomic primitive. OpenCode authentication and live model calls depend on the owner's existing OpenCode login/provider credentials and must not be bypassed or assumed.
- **Next action:** Fix secure rename and Gemini/provider policy/tests first, then implement and verify OpenCode ACP integration.

## 2026-12-31 — OpenCode Agents UI, generation approval retry, and full verification

- **Request / symptom:** Complete the continuation of the provider health, paid-risk policy, Termux compatibility, and OpenCode ACP integration scope without overwriting existing uncommitted work.
- **Read-only audit:** Reviewed the OpenCode ACP backend (`runtime/app/opencode_acp/`), security/proposal/workspace integration points, provider pricing/approval/runtime code, Models and Agents frontend flows, existing tests, and live provider status. Confirmed the paid `test-generation` response created an approval but did not return its ID, so the Models page retry could not consume it.
- **Implementation:**
  - Added the OpenCode ACP panel inside the existing Agents page (`frontend/src/pages/Agents/OpenCodePanel.tsx`, `AgentsPage.tsx`) plus `streamOpenCodeSession` SSE support in `frontend/src/services/api.ts`: status/limitations, ACP diagnostics, approval request/approve/start flow, streaming events, session history/detail, cancellation, and proposal review links.
  - Fixed paid generation approval retry: `ProviderError` now carries optional `approval_id`; `_authorize_paid_candidate` includes it; `test_generation` returns it on `approval_required`; Models page shows `Approve & retry`, approves the pending request, and retries with `{ model, approval_id }`.
  - Hardened OpenAI-compatible/OpenRouter pricing parsing with exact `Decimal` validation so negative, nonnumeric, extra-fee, underflow, and tiny positive prices cannot be treated as verified free.
  - Added/updated tests: `runtime/tests/test_opencode_acp.py` (11), `frontend/src/pages/Agents/AgentsPage.test.tsx` (4), `frontend/src/pages/Models/ModelsPage.test.tsx` (1), and provider pricing/generation cases in `runtime/tests/test_usage_router_providers.py`.
- **Security / compatibility review:** Paid hosted generation and OpenCode sessions still require single-use `paid_usage` approvals; unknown/tiny/negative hosted pricing fails closed. OpenCode runs in a disposable isolated workspace copy, denies shell/network/external actions, maps edits to reviewable proposals, and leaves project writes behind `proposal_apply` approval. No host-shell fallback. No live paid model call was made.
- **Tests run:**
  - `runtime/.venv/bin/pytest -q runtime/tests`: **320 passed, 21 skipped** (expected platform/opt-in skips: Linux-only bwrap, Windows ACL, delegated cgroup).
  - `runtime/.venv/bin/pytest -q tests/test_usage_router_providers.py -k "pricing or generation"`: **7 passed, 14 deselected**.
  - `frontend`: `node node_modules/vitest/vitest.mjs run src/pages/Models/ModelsPage.test.tsx src/pages/Agents/AgentsPage.test.tsx`: **5 passed** (2 files).
  - `frontend`: `npm test`: **82 passed** (12 files).
  - `frontend`: `node node_modules/typescript/bin/tsc -b`: passed.
  - `frontend`: `npm run build`: passed (Vite build, 2285 modules, 13.71s).
- **CI:** Not yet run for these changes; push/CI verification pending.
- **Commit(s):** Pending.
- **Live verification:** Restarted the local loopback environment safely via `bash scripts/stop-local.sh && bash scripts/start-local.sh`; backend `/api/v1/health` returned `status: ok`, frontend `/`, `/agents`, `/models` returned HTTP 200. Live OpenCode status reports CLI `1.19.3`, protocol `1`, available; live ACP diagnose returned `ok: true`, auth `ready`, model `9router/Coding`, `session_created: true` (diagnostics only; no model call).
- **Remaining gaps / risks:** Real Gemini chat generation and paid model execution remain unverified locally (no live paid call without explicit approval and provider key/runtime confirmation). OpenCode authenticated model execution remains unverified until an approved session completes. Local branch `feature/capability-completion` and `origin/main` histories have diverged (290 commits not on `origin/main`; 42 commits on `origin/main` not in this branch), so a direct non-force push to `origin/main` cannot fast-forward without reconciliation.
- **Next action:** Review final diff; commit changes on the authorized branch and attempt integration according to branch permissions without force-pushing or overwriting remote work. Run CI and verify results.

### 2026-12-31 — OpenCode/provider commit and push check

- Committed the completed scope as `b0b4accb` (`feat(agents): add OpenCode ACP panel and fix paid generation retry`) on `feature/capability-completion`.
- Verified `git fetch origin` and attempted `git push --dry-run origin HEAD:main`: **rejected (`non-fast-forward`)** because `origin/main` has diverged. At check time `feature/capability-completion` had 290 commits not on `origin/main`, while `origin/main` had 44 commits not in this branch (`HEAD...origin/main` = `290 44`), including new upstream provider/router work.
- No force-push, branch deletion, merge, or remote main update was performed. No remote branch was updated by this step; CI for these changes remains pending. Integration requires a non-destructive reconciliation decision (for example, a reviewed merge/cherry-pick onto a branch based on current `origin/main`) before pushing to `main`.
