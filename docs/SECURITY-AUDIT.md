# Security and Reliability Audit

Date: 2026-12-27. Scope: `runtime/` (FastAPI local runtime) and `frontend/`
(React/Vite single-page app), CI workflow, packaging scripts, and dependency
manifests on branch `local-foundation`.

## Findings and fixes

| # | Area | Finding | Fix / status |
|---|------|---------|--------------|
| 1 | SSRF guard (`runtime/app/core/netguard.py`) | IPv4-mapped IPv6 literals such as `http://[::ffff:169.254.169.254]/` bypassed the link-local/metadata network check, and IPv6 link-local (`fe80::/10`) was not rejected for literal URLs. HTTPS hostnames that resolved to private, loopback, or reserved addresses were accepted. | Fixed: `_blocked_reason()` unwraps `ipv4_mapped` and always rejects link-local/metadata, unspecified, multicast, and reserved addresses. HTTPS hostnames outside local names are resolved during validation and rejected if any address is blocked or non-global. Covered by 5 new tests in `runtime/tests/test_netguard.py`. |
| 2 | Truth drift in Security Center / capability matrix | `multi_user_rbac` still reported "NOT IMPLEMENTED" (single-user, no login layer), `remote_access` reported "IMPLEMENTED BUT UNVERIFIED", `github_connection` was "UNVERIFIED", and loopback/network-policy text predated the remote-access and RBAC work. | Fixed in `runtime/app/security/service.py` and `runtime/app/api/routes.py`: RBAC is `IMPLEMENTED AND VERIFIED`, remote access is `IMPLEMENTED AND VERIFIED` with proxy-loopback details and live LAN-IP evidence, GitHub read connection is `IMPLEMENTED AND VERIFIED` with writes still mock-tested only, loopback/network/preview/terminal text matches current behavior, and the portable Linux bundle is listed as a verified runtime capability (native installers remain not implemented). Tests updated in `test_health.py` and `test_security_stop.py`. |
| 3 | Reproducible frontend builds | `frontend/package.json` requested core dependencies as `"latest"` and CI ran `npm install`, so fresh runners could silently pick new major versions. | Dependencies pinned to the exact lockfile versions (React 19.3.1, Vite 8.4.6, TypeScript 7.1.2, etc.), `package-lock.json` refreshed, and all CI jobs now use `npm ci`. |
| 4 | Dependency vulnerabilities | Needed a fresh advisory check. | `npm audit --omit=dev --audit-level=high` and full `npm audit --audit-level=moderate` both reported 0 vulnerabilities (after retrying with IPv4-first DNS on Termux). `pip-audit --local` inside `runtime/.venv` reported "No known vulnerabilities found" (the local `nexus-ide-runtime` package itself is not on PyPI and was skipped). |
| 5 | DNS rebinding in outbound HTTP (`runtime/app/core/netguard.py`, `runtime/app/providers/http.py`) | Configured URLs were validated before the HTTP client resolved the hostname again, so a hostile DNS answer could change between validation and connection; provider, MCP, and GitHub clients all shared this gap. | Fixed: `resolve_pinned_target()` re-resolves and validates every address at request time; `PinnedNetworkTransport` (now the default in `build_http_client()`) rewrites the URL host to a validated IP literal from that same answer, preserves the original `Host` header and TLS SNI/hostname via `sni_hostname`, falls back only across validated addresses, and callers keep redirects disabled. Test transport overrides still bypass pinning only in tests. Covered by 11 tests in `runtime/tests/test_dns_pinning.py` (pin/Host/SNI, default-port Host, 6 blocked rebound destinations, multi-address fallback, real TLS handshake with hostname verification, and real certificate-hostname mismatch rejection). |
| 6 | Multi-user resource ownership and admin-only surfaces | Ownership gates covered projects and workspace routes, but chats/messages/streams, memory, workflows/schedules/runs, approvals, proposals, terminal runs/sessions, orchestrator/agent runs, usage summaries/budget lists, and several global configuration mutations were not consistently owner-scoped; admin-only enforcement stopped at user management and a few mutations, and non-admin overviews exposed provider key hints and GitHub metadata. | Fixed: request principals propagate through a `ContextVar` (`runtime/app/auth/principal.py`); migration `008_ownership.sql` adds `owner_id` columns/indexes to chats, workflows, and approvals and backfills from linked project/proposal/run/chat records; services enforce owner scope or derive access through `get_project()` (foreign IDs return not-found/404); linked/background cleanup uses explicit scoped helpers; terminal internal watchdog/shutdown paths bypass scope only internally. Admin-only middleware now covers users, GitHub, MCP, backups, and security for every method, plus mutations for providers, marketplace, router settings, tool permissions, and usage budgets; non-admin provider key hints and GitHub metadata are redacted; usage summaries and budget lists are scoped to the owner's projects (global budgets remain admin-managed), and router model preview validates project ownership. Covered by 8 tests in `runtime/tests/test_resource_ownership.py` (cross-user projects/workspace/memory, chats/messages/streams, workflow definitions/runs, approvals/proposals, terminal/orchestrator records, admin-only + redaction, usage/budget scoping and global configuration gates, and raw-SQL migration backfill). Full suite: 188 passed + 8 skipped on Termux, 196 passed in Linux CI run 52107020206. Capability matrix text updated to match. |
| 7 | Interactive PTY input on Python 3.12 (`runtime/app/terminal/interactive.py`) | The new real-bwrap interactive PTY integration tests failed in Linux CI because `send_input` wrote through `transport.fileno()`, which asyncio's `_UnixReadPipeTransport` does not expose on Python 3.12 (`AttributeError`). Fake-shell tests could not catch this because they bypass `_write_fn`. | Fixed: `_write_fn` now writes to the retained PTY master file descriptor from `os.openpty()`, still translating `OSError`/`ValueError` into `SessionError`. Covered by 2 real bwrap PTY integration tests (TTY input/output, project-scoped write, hidden `/etc/passwd` and `/root`, cleared host environment, PID namespace, natural exit + SSE closed event, explicit close) plus fake-shell state-machine tests. The real tests now pass in Linux CI run 52107020206 (8/8 bwrap tests inside 196 passed); capability matrix text updated to mark interactive shell `IMPLEMENTED AND VERIFIED` when bubblewrap is available. |

## Controls reviewed and confirmed

- **Authentication:** scrypt password hashes with per-user salts, dummy hash
  timing burn for unknown usernames, opaque session tokens stored only as
  SHA-256 digests, constant-time comparisons, session expiry, revocation on
  password change/disable, last-enabled-admin protection.
- **Authorization:** admin/editor/viewer roles enforced by tests; admin-only
  user management, GitHub/MCP/backups/security endpoints, credential/provider
  config, marketplace installs/permissions, router settings, tool permission
  overrides, usage budgets, and emergency stop; non-admin sessions are scoped
  to owned projects through `get_project()` or their own `owner_id` across
  workspace, chats/messages/streams, memory, workflows/schedules/runs,
  proposals, approvals, terminal runs/sessions, orchestrator/agent runs, and
  usage summaries/budget lists; foreign resources return 404/not-found.
- **Remote boundary:** non-loopback binding requires explicit opt-in and a
  strong token; forwarded/proxied loopback requests are no longer auto-trusted;
  `NEXUS_DISABLE_LOOPBACK_BYPASS=1` removes the bypass; validated by tests and
  a 79/79 live LAN-IP run via `scripts/verify-lan.py` (also 79/79 in Linux CI
  run 52107020206) plus an earlier 22/22 manual boundary run (see
  [REMOTE-ACCESS.md](REMOTE-ACCESS.md)).
- **Outbound HTTP / SSRF:** every provider, MCP, and GitHub request goes
  through `PinnedNetworkTransport`: the hostname is resolved and every answer
  validated immediately before connecting, the socket connects only to a
  validated IP literal, the original hostname is kept for `Host` and TLS
  SNI/certificate verification, and redirects are disabled. `validate_http_url`
  rejects non-HTTP schemes, embedded credentials, fragments, blocked hostnames,
  link-local/metadata/reserved addresses (including IPv4-mapped IPv6), private
  or loopback DNS answers for non-local HTTPS hosts, and plain HTTP off-local.
- **Workspace safety:** path resolution, symlink rejection, SHA-256 write
  preconditions, and approval-gated rename/delete/import are covered by
  workspace tests; previews are fetched with auth and rendered script-free
  from blob URLs with injected CSP.
- **Terminal and tools:** explicit single-use approvals bound to kind/subject/
  payload; real bubblewrap one-shot and interactive PTY isolation verified on
  Linux CI (network denial, PID isolation, project-scoped writes, host
  path/environment hiding, timeouts, PTY I/O, natural exit + SSE close,
  explicit close); host shell fallback intentionally absent. Interactive shell
  capability is reported as `BLOCKED ON THIS HOST` when bubblewrap is absent
  and `IMPLEMENTED AND VERIFIED` when the sandbox probe succeeds.
- **Secrets:** tracked-file scan found no real credentials (only a UI
  placeholder and redaction regexes); the vault key is created with `0600`
  permissions and AES-256-GCM encryption; admin API responses return masked
  key hints only, non-admin provider metadata hides key hints entirely, and
  non-admin GitHub connection overviews return redacted metadata
  (`managed_by_admin: true`, no requirements/write actions); audit export tests
  assert secrets are absent.
- **Web hardening:** strict API CSP, SPA CSP with blob-only framing for
  previews, `nosniff`, frame denial outside previews, same-origin resource
  policy, permissions policy, CORS restricted to configured origins, trusted
  hosts, per-client rate limiting, security headers on 429/401 responses.
- **Reliability:** SQLite migrations/integrity checks, startup crash recovery,
  backups with checksums/restore safety copies, graceful shutdown cleanup, CI
  runs backend, frontend, Playwright E2E, and a portable-bundle smoke test.

## Residual risks and explicit limits

- **Legacy/unowned rows and system-wide state:** records without an `owner_id`
  (pre-accounts data, or records created by a system/background context before
  any owner is attached) are visible only to local/admin principals; non-admin
  accounts cannot read or modify them. `008_ownership.sql` backfills linked
  chats, workflows, and approvals, but unlinked rows remain ownerless and
  admin/local-only. System-level configuration and global budgets are shared
  and admin-managed; background processing with no request principal runs
  system-scoped, while user-started background work inherits the matching owner
  scope.
- **Loopback trust:** direct loopback requests are treated as the local
  operator by design; any process on the device can reach the local API unless
  accounts are created and used. Set `NEXUS_DISABLE_LOOPBACK_BYPASS=1` for
  strict token enforcement even locally.
- **No transport encryption:** remote mode has no built-in TLS; use a VPN or
  HTTPS reverse proxy. Full disk encryption is still not implemented.
- **Unverified external integrations:** GitHub writes are mock-tested only;
  third-party MCP servers, Ollama/LM Studio, and hosted model providers were
  not available on this host. Real interactive bwrap PTY sessions are covered
  by Linux CI integration tests; a two-physical-device LAN run remains
  unverified (the 79-check LAN script passed on a LAN-IP socket and in Linux CI
  against the runner's LAN address).
- **Packaging:** the portable bundle is not a native installer and requires
  Python 3.11+ plus first-run pip network access; native Tauri/desktop
  installers are not built.


## Follow-up verification — credential-vault key path (2026-12-29)

The capability-completion branch adds defense-in-depth to the AES-GCM credential vault:

- The vault key reader rejects symbolic links and non-regular files. It uses `O_NOFOLLOW` where available and validates the opened file descriptor with `fstat`.
- POSIX vault data directories are set to owner-only `0700`; vault key files are set to owner-read/write `0600`, including existing key files.
- New key files are created exclusively (`O_EXCL`), written and flushed, then `fsync` is called. A concurrent creator is handled by reopening and validating the existing key.
- Read-only key lookup does not create a missing key.
- Five regression tests were added in `runtime/tests/test_vault_key_security.py`; runtime CI passed in run [#626](https://github.com/sabbirtdx/nexus-ide/actions/runs/52513592558).

**Platform and data-at-rest limits:** POSIX mode enforcement is not Windows ACL enforcement; Windows ACL behavior remains unimplemented/unverified. SQLite and workspace contents are not encrypted by this change. The SQLite data directory and database file are restricted to owner-only POSIX permissions by the connection layer, but this is access control, not encryption. Full database/workspace encryption remains not implemented.


## Follow-up verification — workspace file permissions (2026-12-29)

The POSIX descriptor-based workspace writer now prevents a file's group/other permission bits from being carried forward during an atomic rewrite. It preserves only the owner's permission bits (including owner execute when present). This closes a gap where an existing workspace file created with permissive mode bits could retain those bits after an API rewrite.

Two regression tests cover rewriting a group/world-readable file to owner-only mode and preserving owner execute while stripping group/other access. These tests are pending CI verification on the current branch. This is POSIX filesystem access control, not file-content encryption; Windows workspace ACL behavior remains unverified.


## Follow-up verification — Windows credential-vault ACLs (2026-12-29)

The capability branch now includes a Windows-specific ACL enforcement path for the credential-vault directory and key file:

- Adds the Windows-only pywin32 runtime dependency; POSIX and Termux installations do not install it.
- Applies a protected DACL granting full control only to the current user, LocalSystem, and the local Administrators group. Directory ACEs inherit to newly created children.
- Opens the target with Windows reparse-point handling, rejects symlinks/junctions/reparse points, applies the DACL through the opened handle, then verifies the exact allowed principals and access masks.
- Vault initialization secures the data directory before key creation. Existing key files are secured before reading; newly created keys are secured after writing. Any ACL failure raises a vault error (fail closed) rather than silently falling back to permissive access.
- Adds Windows-only regression tests for directory/key DACL enforcement, idempotence, and reparse-point rejection, plus a dedicated windows-latest CI job.

**Verification status:** code and Windows CI coverage have been pushed to feature/capability-completion; the new Windows runner has not yet completed. Do not classify Windows ACL protection as verified until that job passes. This change protects the credential-vault key path only; SQLite and workspace contents remain unencrypted. Local Administrators and SYSTEM retain access by design, and administrators can take ownership of files.


### Windows ACL verification result — CI run #652 (2026-12-29)

The Windows vault ACL job passed in [GitHub Actions run #652](https://github.com/sabbirtdx/nexus-ide/actions/runs/52517769197). The same run passed Linux runtime tests, frontend tests/build, one-command setup smoke, Playwright browser E2E, LAN-boundary/ownership verification, and portable Linux bundle smoke.

The verified scope is limited to the credential-vault directory and key file on the Windows CI runner. It does not establish Windows ACL hardening for project workspace files, encrypt the SQLite database/workspaces, or replace a physical Windows-device installation test.


## Follow-up verification — Windows SQLite database ACLs (2026-12-29)

The Windows DACL helper is now also used by the SQLite connection layer:

- The local data directory receives a protected DACL before SQLite can create the database or journal/WAL sidecars.
- Existing database files are checked for reparse points and secured before SQLite opens them.
- The database file DACL is verified again after connection; ACL failures stop database access rather than falling back to permissive access.
- The DACL policy grants full control to the current user, LocalSystem, and local Administrators. This is access control, not SQLCipher/database encryption.
- A Windows regression test creates and reopens a SQLite database through the normal connection helper.

**Verification:** Windows ACL tests, including the SQLite database test, passed in [CI run #660](https://github.com/sabbirtdx/nexus-ide/actions/runs/52519257890). All six jobs in that run passed. This does not encrypt SQLite pages, establish workspace-file ACL protection, or replace a physical Windows-device test.


## Windows local-data ACL follow-up — 2026-12-29

The protected Windows DACL policy now covers more than the credential vault:

- **SQLite:** data directory and existing database files are secured before opening; existing -wal, -shm, and -journal sidecars are secured before SQLite can use them. Newly created sidecars inherit the protected directory DACL. The database file is verified again after connection.
- **Workspace:** the workspace root and project root are secured; Windows filesystem operations secure each traversed parent directory and each existing file before reads/mutations. Newly created nested directories and files receive protected ACLs. Reparse points are rejected.
- **Backups:** the data and backups directories receive protected ACLs; existing backup archives are secured before use; new archives are secured after atomic publication. Backup symlink/junction checks occur before path resolution.

The DACL grants full access only to the current user, LocalSystem, and local Administrators. Failures are fail-closed. This is filesystem access control, **not** SQLCipher or workspace-content encryption.

**Verification:** [CI run #671](https://github.com/sabbirtdx/nexus-ide/actions/runs/52520883272) passed all six jobs, including Windows ACL tests for vault, SQLite, workspace, and backup paths. A physical Windows device test remains outstanding.


## Static preview hardening — 2026-12-29

The HTML preview path now removes script nodes, stylesheet links, base elements, forms, nested frames/objects/embeds, meta refresh redirects, and navigable anchor targets before creating the sandboxed blob document. The blob CSP adds a navigation restriction. The iframe remains sandboxed without script, form, popup, or top-navigation permissions. Frontend regression tests exercise malicious script, refresh, anchor, iframe, and form content. Verified in [CI run #679](https://github.com/sabbirtdx/nexus-ide/actions/runs/52521713639), all six jobs passed.


## Backup/restore temporary-file hardening — 2026-12-29

- Temporary plaintext ZIP archives are now created inside the protected backups directory, not the shared OS temporary directory; POSIX mode is 0600 and Windows DACL is verified before writing.
- SQLite snapshot, verification, and restore temporary files receive restrictive POSIX permissions or a protected Windows DACL before database content is written.
- Database restore uses the normal protected database connection helper.
- Workspace restore protects the root, staging tree, nested directories, and restored files; failed full-tree swaps attempt to restore the original workspace.
- Vault-key restore protects its temporary and final files.
- Archive manifest and restore paths reject Windows-style traversal, drive syntax, symbolic links, and reparse points.

**Verification:** [CI run #693](https://github.com/sabbirtdx/nexus-ide/actions/runs/52522590190) passed all six jobs, including Windows backup creation/verification/restore and cross-platform runtime tests. This is filesystem access control, not encrypted SQLite or workspace content.
