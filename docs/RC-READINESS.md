# Release Candidate Readiness & Classification Matrix

Evidence date: 2026-12-29. Active implementation branch: `feature/capability-completion` (187 commits ahead of `main`, 0 behind at the latest branch comparison). Latest full CI evidence: [run #702](https://github.com/sabbirtdx/nexus-ide/actions/runs/52527948909), all 6 jobs passed. This document classifies
requirements into verified, implemented-but-unverified, blocked on this host,
and not implemented. It is the release-gate summary; detailed evidence lives in
`docs/FINAL-STATUS.md`, `docs/PROJECT-REPORT.md`, and `docs/SECURITY-AUDIT.md`.

## Classification vocabulary

- **Verified:** reproducible test or live run recorded with a command/run ID.
- **Implemented, unverified live:** code and tests exist, but the real external
  dependency was not exercised here.
- **Blocked on this host:** the platform cannot run the real path; CI evidence
  may still exist for the path.
- **Not implemented:** not claimed and listed in `GET /api/v1/capabilities` →
  `not_implemented`.

## Classification matrix

| Area | Classification | Evidence | Remaining gate |
|---|---|---|---|
| Runtime CLI, loopback boundary, single-port SPA hosting, migrations 001–008, crash recovery | Verified | 245 backend tests passed in Linux CI run `52468315471`; earlier Termux baseline was 188 passed + 8 platform skips | None for the verified scope |
| Projects, workspace files, guarded writes, search, import, diff, editor | Verified | Backend tests, Vitest, Playwright workspace authoring/preview flow in CI run `52107020206` | None for the verified scope |
| Providers, router, budgets, usage accounting | Verified with local loopback stubs; **live external providers implemented, unverified live** | Loopback integration tests; provider config enforced key and fee opt-in; security URL policy | Live Ollama/LM Studio and hosted-provider check on a network-enabled machine |
| Chats/SSE, agents, orchestrator runs, proposals, approvals, memory, workflows | Verified | Backend tests, Vitest, Playwright route and workspace flows in CI | None for the verified scope |
| Local accounts, bearer sessions, RBAC, per-owner resource isolation | Verified | 79/79 LAN script checks in latest CI run `52468315471`; 8 ownership tests; mock-peer tests | Two physical devices unverified |
| Remote access (token-guarded LAN/reverse proxy) | Verified over a real single-host LAN-IP socket; **two-device path unverified** | 79/79 script locally and in CI over runner LAN address; earlier manual 22/22 run | Run `scripts/verify-lan.py` from a second physical device; TLS proxy/VPN test |
| Terminal sandbox (one-shot + interactive PTY) | Verified with real bubblewrap in Linux CI; **blocked on this Termux host** | 8/8 bwrap tests included in the latest 245-test CI run `52468315471` (6 one-shot + 2 real PTY); API refuses host fallback | Optional manual smoke on a Linux host with `bubblewrap`; host support is required |
| Plugin marketplace | Verified locally against temporary catalogs | Backend tests, frontend tests, plugin install/permission tests | No remote registry or third-party plugin support |
| MCP stdio and HTTP | Verified with local stdio subprocess + HTTP JSON-RPC stub; **live remote MCP unverified** | Loopback integration tests; SSRF/pinned transport tests | Live MCP server check |
| GitHub read-only | Verified live (11/11 against api.github.com) | Token supplied only via env, profile/repos/test/masked overview, no token leak | None for read-only |
| GitHub writes (branch/commit/PR) | Implemented, mock-tested only | Backend tests; approval payload binding; DNS-pinned HTTPS transport | Isolated test repository + explicit approval to run live writes |
| Security controls (SSRF, DNS pinning, audit redaction, vault, emergency stop, rate limiting, security headers) | Verified | Backend tests; 11 DNS-pinning tests; all 7 recorded `docs/SECURITY-AUDIT.md` findings fixed; `npm audit` 0 vulnerabilities; `pip-audit --local` clean | None open from the recorded audit; verify new findings via standard review |
| Frontend unit/type/build | Verified | 75 Vitest tests, `tsc -b`, and Vite production build in CI run `52468315471` | None |
| Browser E2E (Playwright) | Verified in Linux CI; **not runnable on this host** | 26/26 in latest CI run `52468315471`; specs under `frontend/e2e` | None for CI; local Termux cannot run it |
| Portable Linux bundle | Verified in Linux CI | Clean extraction, first-run install, health/SPA/assets/capabilities smoke in CI | Target machine needs Python 3.11+ and first-run network |
| Native desktop packaging (Tauri/Electron) | **Not implemented** | Evaluation only in `docs/DESKTOP-PACKAGING.md` | Decide Python sidecar distribution, signing, update path, build runners |
| TLS tunnels/relays, full-disk encryption, auto commit/push, cloud deploy, full JS preview, untrusted extension runtime, computer use | **Not implemented** | Listed in `not_implemented` and docs | Product decision/design |

## Release-candidate decision

NEXUS IDE is a **local-foundation release candidate for single-host local use
and LAN tests behind a trusted network or TLS proxy**. It is not a production
GA release yet. The following gates remain before a broader RC/GA claim:

1. **Two physical LAN devices:** run `scripts/verify-lan.py` from a second device
   and record the result.
2. **Live model provider:** exercise one local model (Ollama/LM Studio) and one
   hosted provider with real credentials.
3. **Live remote MCP:** connect one real MCP server over HTTP and one over stdio.
4. **GitHub writes:** run a branch/commit/PR approval flow against an isolated
   test repository with explicit approval.
5. **Native installer decision:** either accept the portable bundle as the
   release artifact or implement Tauri/Electron after the Python sidecar
   question is settled.
6. **Optional terminal smoke:** on a Linux host with bubblewrap, manually
   exercise one-shot and interactive PTY sessions; CI already verifies the real
   path.

## Latest CI evidence

Latest full automated verification: [GitHub Actions run #511](https://github.com/sabbirtdx/NEXUS-IDE/actions/runs/52468315471) — 245 runtime tests, 75 frontend tests, 26 browser E2E tests, 79 LAN-boundary checks, and portable Linux bundle smoke test all passed. These are CI results, not physical Termux/two-device/live-provider verification.

Windows/macOS native installers are not claimed; the portable bundle is the
current packaging artifact.


## New verification evidence — 2026-12-29

Latest capability-branch CI run: [GitHub Actions run #626](https://github.com/sabbirtdx/nexus-ide/actions/runs/52513592558), commit `d644c0183b78627c39911a63c7c5e10bf1fbd2fe`.

- Frontend unit tests, type/build job: passed.
- Local runtime tests: passed.
- One-command local setup smoke: passed.
- Playwright browser E2E test command: passed.
- LAN-boundary / ownership-isolation verification step: passed.
- Portable Linux bundle build and smoke test: passed.
- The browser E2E job was still completing its post-job cleanup at the time this note was written; all test and verification steps in that job had completed successfully.

### Credential-vault key-file hardening

The capability branch now rejects symlink and non-regular vault key paths, uses no-follow open where supported, and enforces POSIX owner-only permissions (`0700` data directory, `0600` key file). Five regression tests were added and the runtime CI job passed. Windows ACL enforcement is not verified. This does not encrypt SQLite or workspace files.

This CI run is automated Linux evidence. It does not establish a real Termux device test, Windows ACL verification, two-physical-device LAN verification, live provider/MCP tests, or production-release readiness.


### Windows credential-vault ACL work — CI pending

The capability branch now applies a protected Windows DACL to the vault data directory and key file, rejects reparse-point paths, verifies the allowed principals/access masks, and fails closed on ACL errors. A dedicated windows-latest CI job passed the Windows ACL and vault key regression tests in [run #652](https://github.com/sabbirtdx/nexus-ide/actions/runs/52517769197). Vault key-path ACL protection is classified as verified on the Windows CI runner. SQLite and workspace encryption remain unimplemented; Windows workspace ACL behavior and a physical Windows-device install remain unverified.


## Capability-branch verification update — 2026-12-29

Latest full CI for the current capability-completion branch: [run #660](https://github.com/sabbirtdx/nexus-ide/actions/runs/52519257890), all 6 jobs passed.

- Windows ACL tests now cover vault directory/key and SQLite database creation/reopen through the runtime connection helper.
- Local runtime tests, frontend type/build, one-command local setup, Playwright E2E, LAN boundary/ownership checks, and portable Linux bundle smoke all passed.

**Updated scope:** Windows vault and SQLite file access-control policy is CI-verified. This does not mean SQLite contents are encrypted. SQLCipher, workspace-content encryption, comprehensive Windows workspace ACLs, physical Windows installation, physical Termux verification, two-device LAN testing, and live third-party integrations remain separate gates. This CI result alone is not a production GA release decision.


## Windows local-data ACL update — 2026-12-29

[CI run #671](https://github.com/sabbirtdx/nexus-ide/actions/runs/52520883272) passed all six jobs. Windows ACL tests now cover:

- Vault directory/key file.
- SQLite data directory, database file, and pre-existing WAL/SHM/journal sidecars.
- Workspace root, project root, traversed directories, and accessed files.
- Backup directory and backup archives, including reparse-point rejection.

The policy fails closed and grants full access only to the current user, LocalSystem, and local Administrators. This is OS-level access control, not content encryption. SQLCipher, workspace encryption, physical Windows-device verification, Termux verification, and two-device LAN testing remain open release gates.


## Preview and encryption decision update — 2026-12-29

- Static HTML preview sanitization and frontend regression tests passed in [CI run #679](https://github.com/sabbirtdx/nexus-ide/actions/runs/52521713639), all six jobs passed.
- SQLCipher, workspace-content encryption, and dynamic Vite/React preview remain open. Their platform, key-management, backup/restore, and network-isolation gates are documented in [ENCRYPTION-AND-PREVIEW-DECISIONS.md](ENCRYPTION-AND-PREVIEW-DECISIONS.md).
- No storage migration or public network exposure was introduced.


## Backup/restore hardening update — 2026-12-29

[CI run #693](https://github.com/sabbirtdx/nexus-ide/actions/runs/52522590190) passed all six jobs. Backup/restore now protects temporary plaintext ZIP and SQLite files, secures Windows restore staging and vault-key files, uses the protected database connection during restore, and rejects cross-platform traversal/reparse paths. These controls do not encrypt SQLite or workspace contents. SQLCipher and workspace-content encryption remain release gates.


## Authoritative capability-branch status — 2026-12-29

This section supersedes earlier matrix rows and historical notes above wherever they conflict. Earlier entries are retained as a chronological record of how the branch evolved.

| Area | Current status | Evidence / boundary |
|---|---|---|
| Runtime, workspace, agents, approvals, Git inspection and approval-gated local commit/push | Implemented; automated tests pass | Live third-party remote push remains unverified. |
| Windows local-data access controls | Implemented; Windows CI passed | Protected DACLs cover vault key, SQLite DB and sidecars, workspace traversal/files, backup directory/archive and restore staging. This is OS-level access control, not content encryption. |
| POSIX local-data access controls | Implemented; Linux CI passed | Data directory/key/database and sensitive temporary restore artifacts receive restrictive permissions. |
| Backup/restore | Hardened; automated tests pass | Protected temporary ZIP/SQLite artifacts, restore staging, rollback handling and cross-platform archive path validation. Backup encryption remains passphrase-based AES-GCM when explicitly used. |
| Static HTML/SVG preview | Implemented with strict sanitization and sandboxing | Scripts, forms, embedded frames, refresh redirects and navigation targets are stripped; iframe remains script-free. |
| Dynamic Vite/React preview | Not implemented; intentionally blocked pending architecture | Requires isolated project process/network namespace and authenticated loopback proxy with WebSocket, DNS-rebinding, host-access and cross-project defenses. |
| SQLite content encryption (SQLCipher) | Not implemented | No production storage migration; Termux ARM64 build, key provider, recovery, backup/restore compatibility and reversible migration gates remain open. |
| Workspace content encryption | Not implemented | Current workspace files are plaintext on disk with OS access controls. No custom crypto format or unsafe in-place encryption. |
| Secure remote tunnel/TLS termination | Not implemented as a built-in feature | User-owned VPN/SSH/TLS proxy remains the intended optional route; public exposure is not claimed. |
| Native desktop installers / computer use / cloud deployment adapter | Not implemented | Optional future capabilities; not required for local-first operation. |

### Current CI evidence

[GitHub Actions run #696](https://github.com/sabbirtdx/nexus-ide/actions/runs/52523140492) completed successfully with all six jobs:
- Local runtime tests
- Frontend typecheck, unit tests and production build
- One-command local setup smoke
- Windows ACL security tests
- Playwright browser E2E and LAN-boundary/ownership checks
- Portable Linux bundle build and smoke test

CI success does not substitute for physical Android/Termux testing, two-physical-device LAN testing, live model-provider/MCP testing, or live GitHub write testing. No merge to `main`, public deployment, or release is implied by these results.


## Latest capability-completion verification — 2026-12-29

[CI run #702](https://github.com/sabbirtdx/nexus-ide/actions/runs/52527948909), commit `22e06b31aeecaff5c4a13520ef93e1b61b73cdba`, passed all six jobs:

- Local runtime tests — passed.
- Frontend unit tests, typecheck and production build — passed.
- One-command local setup smoke — passed.
- Windows vault/local-data ACL security tests — passed.
- Portable Linux bundle build and clean-extraction smoke — passed.
- Playwright Chromium browser E2E — passed.

The static HTML preview regression suite now also verifies removal of inline event handlers (`onload`, `onerror`), `ping`, and `srcdoc`, in addition to scripts, meta refresh, external navigation targets, embedded frames, and forms. This is defense-in-depth for the existing static-only preview; it is **not** dynamic JavaScript/dev-server preview.

## Release and deployment gate — current decision

The branch is a tested local-foundation candidate, not a production GA release. The CI run above verifies the automated Linux/Windows-runner scope, but does not close these real-environment gates:

1. Physical Android/Termux installation and workflow smoke on the target device.
2. Two-physical-device LAN access verification.
3. Live model provider (Ollama/LM Studio or hosted provider) with a real endpoint/credential.
4. Live remote MCP server verification.
5. Approval-gated GitHub branch/commit/PR flow against an isolated test repository.
6. User decision on accepting the portable Linux bundle as the initial public release artifact; it is not a native Android/Windows/macOS installer.

Dynamic Vite/React preview, SQLCipher database encryption, workspace-content encryption, built-in TLS/tunnel, native desktop installers, cloud deployment adapters, and computer use remain explicitly unimplemented or blocked by their documented security/platform design gates. They must not be advertised as available in a release.

**Deployment boundary:** NEXUS IDE's core product is self-hosted/local-first. A GitHub source release and portable Linux artifact are distinct from deploying a centrally hosted web service. No hosted service, cloud account, DNS change, paid resource, merge to `main`, or public release is performed by this readiness update. A public release should follow the outstanding manual gates and a separate final release approval.


## Latest documentation-commit CI verification — 2026-12-29

[CI run #705](https://github.com/sabbirtdx/nexus-ide/actions/runs/52529253843), for commit `81319e43f0e67a6184d1e63c612409e641339885`, completed successfully with all six jobs:

- Frontend unit tests, TypeScript typecheck and production build — passed.
- Windows vault/local-data ACL security tests — passed.
- One-command local setup smoke — passed.
- Local runtime tests, including the bubblewrap sandbox test job — passed.
- Playwright Chromium E2E and LAN-boundary/ownership checks — passed.
- Portable Linux bundle build and smoke test — passed.

The detailed test counts remain those recorded for full implementation CI run #702: 279 backend tests passed (10 platform-specific skips), 75 frontend tests passed, 26 Playwright tests passed, and 79 LAN-boundary checks passed. Run #705 re-ran the workflow on the documentation refresh commit and confirms that the documented state still passes CI; it does not replace any manual/live-environment gate.

The active branch comparison was rechecked against `main`: `feature/capability-completion` is 187 commits ahead and 0 behind. `main` remains unchanged.

## Conditional release authorization

The project owner has authorized a public source/artifact release and deployment **only after** the documented readiness gates are genuinely passed. This authorization does not waive physical-device or live-integration verification. No central hosted service is required for the local-first product. Until the remaining gates are closed, do not merge to `main`, publish a release, or claim production GA readiness.
