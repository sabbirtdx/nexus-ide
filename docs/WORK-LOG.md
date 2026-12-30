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
