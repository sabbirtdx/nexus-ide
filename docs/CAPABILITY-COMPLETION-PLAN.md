# Capability Completion Plan

## Product boundary

NEXUS IDE remains a public, Apache-2.0, local-first project. The default installation runs on the user's own PC or Android/Termux-compatible environment. No NEXUS-hosted account, paid subscription, proprietary cloud, or centrally operated relay is required to use the core IDE.

Optional integrations must use accounts and credentials owned by the user. A provider may charge for hosting, API usage, DNS, certificates, or bandwidth; NEXUS must not describe those external services as universally free.

No feature may silently commit, push, deploy, expose a network listener, execute an untrusted extension, or control the user's desktop. Destructive and external actions require a fresh, payload-bound approval. Global Emergency Stop must block new work and stop active work where possible.

## Current branch

Implementation branch: `feature/capability-completion`

Base: `main` at `1c8ab5eb3af60360216711e15d76ed8651f63e51`

### Phase 1 — Bounded autonomous agent read tools

**Implemented on this branch; CI verified.**

- Added a bounded agent tool-call loop with a maximum of four tool calls per agent run.
- Agents can request only permission-checked, read-only tools: workspace listing, file reading, workspace search, project-memory search, local Git status, local branches, and staged/unstaged diffs.
- Project ownership is checked before accessing workspace or memory data.
- Tool results are bounded and secret-redacted; audit entries record tool identity and outcome without recording arguments or file contents.
- Global Emergency Stop blocks tool execution.
- File writes remain reviewable proposals; terminal and MCP actions are not exposed to the autonomous loop.
- Regression coverage includes successful workspace/Git read-tool round-trips, secret-path diff exclusions, project ownership, and rejection of terminal execution requests.

CI run #544 passed: 252 backend tests, 75 frontend tests, 26 browser E2E tests, 79 remote-boundary checks, one-command setup smoke, frontend production build, and portable Linux bundle smoke.

## Remaining implementation phases

### Phase 2 — Local Git inspection, approval-bound commits, and remote push

**Read-only inspection, local commit, and explicit remote push are implemented on this branch.**

- Implemented project-scoped Git status, local branch listing, staged/unstaged diff inspection, and remote discovery.
- Uses fixed argument arrays (no shell), project ownership checks, timeouts, bounded output, and disables external diff/textconv/fsmonitor.
- Git diffs exclude common secret/config paths and ignored build directories; untracked files are shown as paths only, never read into the diff.
- Project Workspace includes the local Git panel. Specialist agents may use the same permission-checked Git read tools.
- Local commit requires staged changes and a fresh, single-use `git_write` approval bound to the project, current branch, HEAD SHA, Git index digest, staged diff SHA-256, staged paths, and exact commit message. It uses `git commit-tree` and a compare-and-swap branch ref update; the index is refreshed only when its post-snapshot digest is unchanged.
- Secret/config paths are rejected and the global emergency stop blocks commits. Git identity is read from the user's local/global Git configuration. Commit hooks and automatic signing are not invoked by this low-level commit path.
- Remote push is a separate one-time approval bound to the effective push-URL fingerprint, local HEAD, branch, and explicit branch-to-same-branch refspec. It is HTTPS-only for GitHub, GitLab, and Bitbucket; credential-bearing URLs are rejected; repository-local credential helpers and hooks are disabled; only the user's global credential helpers may run.
- Push never uses force, tags, mirror mode, implicit refspecs, or deployment. Non-fast-forward updates are rejected by Git. CI tests the approval and command boundary with a mocked transport; a real third-party remote and user credential helper have not yet been live-tested.
- Remaining: automatic background commits/pushes remain intentionally unsupported. Expand remote-host support only with an explicit allowlist and security review.

### Phase 3 — Full JavaScript and development-server preview

- Add a project-scoped dev-server supervisor with process identity, bounded logs, health checks, port allocation, restart/stop, idle cleanup, and owner isolation.
- Starting a project-defined command is code execution and must require a fresh approval. Never use an unrestricted host-shell fallback.
- On Linux, require a working sandbox (bubblewrap/user namespaces) for untrusted project commands. Bind the server to loopback only and proxy through the authenticated runtime; do not expose arbitrary project ports.
- Apply resource/time limits and protect preview navigation, WebSocket upgrades, host access, DNS rebinding, and cross-project access.
- Android/Termux hosts without the required sandbox must report the capability as blocked rather than silently weakening isolation.
- Read-only design review confirmed that sharing the host network namespace with a project process is not sufficient: child processes could bind additional ports or interfaces beyond the preview listener. The preview prototype was removed before merge; implementation is blocked until an isolated network namespace plus an authenticated loopback proxy (including WebSocket support and DNS-rebinding/host-access defenses) is available.

### Phase 4 — Application data encryption assessment

- Full-disk encryption is an operating-system/device feature; an application cannot safely enable it or claim it is active on the user's behalf.
- Keep AES-GCM credential-vault and encrypted-backup protections.
- Evaluate an optional SQLCipher-backed database and an encrypted workspace storage design. Do not invent a custom cryptographic format.
- Require an explicit migration/rollback design, key recovery and loss warnings, cross-platform packaging tests, and compatibility checks before changing the default storage format.
- Until a supported encrypted database/workspace implementation is proven, keep full data-at-rest encryption marked not implemented and document OS-level disk-encryption guidance.

### Phase 5 — Secure remote access and tunnel integration

- Do not build or depend on a centrally hosted NEXUS relay.
- Prefer documented, user-owned Tailscale/WireGuard or SSH tunnel configurations; retain the existing authenticated remote-access boundary.
- If an optional local tunnel helper is added, it must be opt-in, bind only to the selected runtime, require approval before exposing a service, show the public endpoint, support immediate revocation, and never expose raw unauthenticated HTTP.
- TLS certificates and tunnel-provider accounts remain user-managed. Built-in TLS termination/relay stays unimplemented unless a separately reviewed, self-hostable design is approved.

### Phase 6 — User-owned cloud deployment adapters

- Add provider adapters behind a common interface, starting with a narrow provider rather than claiming support for every cloud.
- Use the user's own provider account and encrypted credential vault. Show the exact project, build command, output directory, environment-variable names, region, and target before approval.
- Provide a dry-run/plan view and deployment logs. Require a new payload-bound approval for every deployment, rollback, DNS change, or production operation.
- Never upload local secrets or the full workspace by default. Use allowlisted files and an explicit deployment manifest.
- External hosting, domains, build minutes, and API usage may cost money; show provider pricing links and do not promise that all deployments are free.

### Phase 7 — Native desktop packaging

- Evaluate Tauri 2 with a least-privilege Python runtime sidecar; do not expose a general-purpose privileged bridge.
- Build Linux first, then add Windows and macOS CI runners. Package and verify the runtime, data directories, migrations, process shutdown, update/rollback, and uninstall behavior.
- Signing/notarization requires user-owned certificates and platform accounts. Keep portable Linux bundle support.
- Do not claim Android parity from desktop CI.

### Phase 8 — Optional computer-use integration

- Keep computer use disabled by default and local-only.
- Require explicit OS accessibility/screen-capture permissions and per-session consent; expose a visible active indicator and a one-action emergency stop.
- Restrict actions to allowlisted windows and controls, redact screenshots, block password/payment/security dialogs by default, and audit actions without storing sensitive screen content.
- No unattended desktop control, remote-control relay, or credential entry. Android support must be evaluated separately.

## Verification and release policy

- CI remains enabled. Do not run manual tests before the final integrated-testing phase unless separately requested.
- Each implementation phase adds targeted automated tests and updates `GET /api/v1/capabilities` only after its behavior is actually implemented.
- Run the full integrated suite after all planned phases and the demo applications are ready.
- No production deployment, database migration, release, or merge to `main` is authorized by this plan alone.


### Phase 4 progress — credential-vault key-file hardening (2026-12-29)

**Implemented and CI-verified on `feature/capability-completion`.**

- Vault master-key reads reject symbolic links and non-regular files; reads use `O_NOFOLLOW` where the platform provides it.
- On POSIX systems, the vault data directory is restricted to mode `0700` and the key file to `0600`; pre-existing key permissions are tightened.
- New key creation uses exclusive file creation, writes and flushes the key, and calls `fsync`; concurrent creation is handled by safely re-reading the winner's file.
- A missing key in read-only lookup mode remains non-creating.
- Regression tests cover missing-key behavior, owner-only permissions, symlink rejection, non-regular-file rejection, and permission tightening.

**Security boundary / remaining work:** This protects the credential-vault key file on POSIX. It does not encrypt the SQLite database or workspace files. Windows ACL protection has not been implemented or verified. SQLCipher and workspace encryption remain design/evaluation work and must not be treated as complete. No database migration or storage-format change was made.


### Phase 4 progress — Windows credential-vault ACL implementation (2026-12-29)

**Implemented and CI-verified on feature/capability-completion (run #652).**

- Added a Windows-only pywin32 dependency and a dedicated DACL helper.
- Vault data directory and key file receive protected DACLs granting full control to the current user, LocalSystem, and local Administrators; directory entries inherit to children.
- ACL changes are made through opened Windows handles with reparse-point checks, then verified against the exact expected principals and access masks.
- Existing key files are secured before reading; newly created key files are secured before the key is returned to the vault caller.
- ACL setup/verification errors fail closed. No permissive fallback is introduced.
- Added Windows-only regression tests and a windows-latest CI job.

**Verification:** Windows ACL tests passed in [CI run #652](https://github.com/sabbirtdx/nexus-ide/actions/runs/52517769197). The same run passed the full Linux runtime suite, frontend build/tests, local setup smoke, Playwright E2E, LAN boundary checks, and portable Linux bundle smoke. This is key-file access control, not SQLite or workspace encryption. Local Administrators and SYSTEM retain access by design. Windows workspace ACL behavior and a physical Windows-device install remain separate verification gaps.


### Phase 4 progress — Windows SQLite database ACL enforcement (2026-12-29)

**Implemented and CI-verified in run #660.**

- The Windows local data directory is secured before SQLite opens or creates the database, so newly created SQLite files and sidecars inherit the protected directory policy.
- Existing database files are rejected if they are reparse points, secured before opening, and re-verified after connection.
- ACL failures fail closed. The policy allows the current user, LocalSystem, and local Administrators.
- Windows CI now tests SQLite database creation and reopening through the production connection helper.

**Boundary:** This is Windows file access control, not SQLCipher or database-content encryption. Workspace ACL coverage remains incomplete; existing nested workspace content requires a separate safe audit/hardening pass. No database format migration was made.

Latest verification: [GitHub Actions run #660](https://github.com/sabbirtdx/nexus-ide/actions/runs/52519257890), 6/6 jobs passed.


### Windows local-data ACL coverage — implemented and CI-verified (2026-12-29)

- Vault directory and key file: protected DACL and reparse-point rejection.
- SQLite database directory, database file, and pre-existing WAL/SHM/journal sidecars: protected before SQLite use; database ACL re-verified after connection.
- Workspace root/project root and traversed nested directories/files: ACL enforcement on access and mutation; newly created directories/files inherit or receive protected DACLs; reparse points rejected.
- Backup directory and existing/new archive files: protected DACL; backup reparse points rejected before path resolution.

Windows ACL tests passed in [CI run #671](https://github.com/sabbirtdx/nexus-ide/actions/runs/52520883272), with all six CI jobs successful.

**Not completed by this work:** SQLCipher/database-content encryption, workspace-content encryption, physical Windows-device validation, and a comprehensive migration/restore rehearsal. ACLs restrict local OS access but do not encrypt data at rest.


### Static HTML preview hardening — implemented and CI-verified (2026-12-29)

- HTML preview strips script, link, base, form, iframe/frame, object/embed/portal elements.
- Meta refresh and navigable anchor/area href attributes are removed before the preview blob is created.
- A restrictive blob CSP includes a navigation restriction; the iframe remains sandboxed without script or form permissions.
- Frontend regression tests cover malicious script, refresh redirect, external anchor, iframe, and form payloads.

Verified in [CI run #679](https://github.com/sabbirtdx/nexus-ide/actions/runs/52521713639), all six jobs passed.

Dynamic Vite/React preview remains a separate capability and is not enabled by weakening the existing bubblewrap network isolation.

Encryption and preview architecture gates are recorded in [ENCRYPTION-AND-PREVIEW-DECISIONS.md](ENCRYPTION-AND-PREVIEW-DECISIONS.md).


### Backup/restore security hardening — implemented and CI-verified (2026-12-29)

- Temporary plaintext ZIP archives remain inside the protected backups directory instead of spilling to a shared OS temp directory.
- SQLite snapshot, verification, and restore temporary copies receive protected ACLs or POSIX 0600 before writing.
- Restore uses the protected DB connection, secures workspace staging and restored paths, and attempts rollback if the full workspace swap fails.
- Vault-key restore protects temporary and final key files.
- Cross-platform archive path validation rejects Windows-style traversal, drive syntax, symlinks, and reparse points.

Verified in [CI run #693](https://github.com/sabbirtdx/nexus-ide/actions/runs/52522590190), all six jobs passed.

Content encryption remains open; OS ACLs and POSIX permissions are not SQLCipher or workspace encryption.


### MCP stdio process-group cleanup — implemented and CI-verified (2026-12-29)

- Stdio MCP sessions are launched in a dedicated POSIX session/process group. Shutdown now sends SIGTERM to the complete process group, waits for the leader, then sends SIGKILL to any remaining descendants. This prevents child processes from surviving after the MCP parent exits.
- Non-POSIX platforms retain a process-level terminate/kill fallback; full Windows descendant-tree termination remains a separate platform-specific consideration.
- Added a POSIX regression test that launches a child from a mock MCP server and verifies the child does not survive session cleanup.
- The first CI attempt exposed a malformed test fixture; the fixture was corrected before the successful run.

**Verification:** [GitHub Actions run #52566019801](https://github.com/sabbirtdx/nexus-ide/actions/runs/52566019801) passed all six jobs. This verifies the regression test in Linux CI; it does not replace live testing with a third-party MCP server or physical Termux verification.
