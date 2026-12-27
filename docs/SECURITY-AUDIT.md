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

## Controls reviewed and confirmed

- **Authentication:** scrypt password hashes with per-user salts, dummy hash
  timing burn for unknown usernames, opaque session tokens stored only as
  SHA-256 digests, constant-time comparisons, session expiry, revocation on
  password change/disable, last-enabled-admin protection.
- **Authorization:** admin/editor/viewer roles enforced by tests; admin-only
  user management, credential/provider config, backups, GitHub writes, and
  emergency stop; non-admin projects scoped with 404 for foreign projects.
- **Remote boundary:** non-loopback binding requires explicit opt-in and a
  strong token; forwarded/proxied loopback requests are no longer auto-trusted;
  `NEXUS_DISABLE_LOOPBACK_BYPASS=1` removes the bypass; validated by tests and
  a 22/22 live LAN-IP run (see [REMOTE-ACCESS.md](REMOTE-ACCESS.md)).
- **Workspace safety:** path resolution, symlink rejection, SHA-256 write
  preconditions, and approval-gated rename/delete/import are covered by
  workspace tests; previews are fetched with auth and rendered script-free
  from blob URLs with injected CSP.
- **Terminal and tools:** explicit single-use approvals bound to kind/subject/
  payload; real bubblewrap one-shot isolation verified on Linux CI (network
  denial, PID isolation, project-scoped writes, timeouts); host shell fallback
  intentionally absent.
- **Secrets:** tracked-file scan found no real credentials (only a UI
  placeholder and redaction regexes); the vault key is created with `0600`
  permissions and AES-256-GCM encryption; API responses return masked hints
  only; audit export tests assert secrets are absent.
- **Web hardening:** strict API CSP, SPA CSP with blob-only framing for
  previews, `nosniff`, frame denial outside previews, same-origin resource
  policy, permissions policy, CORS restricted to configured origins, trusted
  hosts, per-client rate limiting, security headers on 429/401 responses.
- **Reliability:** SQLite migrations/integrity checks, startup crash recovery,
  backups with checksums/restore safety copies, graceful shutdown cleanup, CI
  runs backend, frontend, Playwright E2E, and a portable-bundle smoke test.

## Residual risks and explicit limits

- **DNS rebinding (SSRF):** URLs are validated before the HTTP client resolves
  the hostname again; a hostile DNS server could change the answer between
  validation and request. Pinning resolved IPs in the HTTP transport is not
  implemented; operators should only configure endpoints they trust.
- **Shared resources:** project ownership is enforced for projects and
  workspace routes, but chats, memory, and workflows remain shared among
  authenticated accounts on the same runtime.
- **Loopback trust:** direct loopback requests are treated as the local
  operator by design; any process on the device can reach the local API unless
  accounts are created and used. Set `NEXUS_DISABLE_LOOPBACK_BYPASS=1` for
  strict token enforcement even locally.
- **No transport encryption:** remote mode has no built-in TLS; use a VPN or
  HTTPS reverse proxy. Full disk encryption is still not implemented.
- **Unverified external integrations:** GitHub writes are mock-tested only;
  third-party MCP servers, Ollama/LM Studio, and hosted model providers were
  not available on this host. Remote interactive shell over real bwrap PTYs and
  a two-physical-device LAN run remain unverified.
- **Packaging:** the portable bundle is not a native installer and requires
  Python 3.11+ plus first-run pip network access; native Tauri/desktop
  installers are not built.
