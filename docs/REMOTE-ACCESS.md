# NEXUS IDE — Remote Access, LAN & Reverse Proxy Guide

Status: remote access is **opt-in and token-guarded**. The security matrix was
verified live on 2026-12-27 over a real non-loopback LAN socket on a single
Android/Termux host (`192.0.0.4:8788`): 22/22 manual boundary checks and 79/79
automated checks via `scripts/verify-lan.py` (the same script passed 79/79 in
Linux CI run 52107020206; see `docs/FINAL-STATUS.md`). A test across **two
physical devices** has not been performed, and the runtime **does not terminate
TLS**.

## What is enforced

- **Loopback by default.** Binding to any non-loopback host is refused at
  startup unless `NEXUS_REMOTE_ACCESS=1` and a `NEXUS_ACCESS_TOKEN` of at least
  16 characters are set. The CLI `--host` flag enforces the same rule.
- **Admin and read-only tokens.** Every non-loopback API request needs
  `Authorization: Bearer <NEXUS_ACCESS_TOKEN>` (or `X-Nexus-Token`).
  `NEXUS_READ_TOKEN` is accepted for `GET`/`HEAD` only; mutations return `403`.
  Tokens are compared in constant time, never logged, and never returned by the
  API. Set both tokens to unrelated random values.
- **Direct loopback stays local admin.** Requests that arrive directly from
  loopback (`127.0.0.1`, `::1`, any `127.0.0.0/8`, or IPv4-mapped
  `::ffff:127.x.x.x`) are treated as the local operator so the local UI keeps
  working without a token.
- **Reverse-proxy loopback bypass is closed.** A loopback request that carries
  proxy forwarding headers (`Forwarded`, `X-Forwarded-For`,
  `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Forwarded-Port`, `X-Real-IP`) is
  **never** auto-trusted:
  - With remote mode enabled it is handled like any remote peer and must
    present a bearer token.
  - With remote mode disabled it fails closed with `401` and a message telling
    the operator to enable `NEXUS_REMOTE_ACCESS=1`.
  - `NEXUS_DISABLE_LOOPBACK_BYPASS=1` forces bearer authentication for **all**
    loopback requests too. Use it when a same-host reverse proxy strips
    forwarding headers; the local browser then needs the token saved in
    Settings → Remote access token as well.
- **Public surface.** Static SPA files (`GET`/`HEAD` for `/` and `/assets/*`),
  `POST /api/v1/auth/login`, and `GET /api/v1/auth/status` are reachable without
  a bearer token (top-level navigation cannot send headers). Every other API
  route, including `/api/v1/health`, requires authentication from non-loopback
  peers.
- **Accounts and roles.** Create local accounts (`admin` / `editor` / `viewer`)
  via `POST /api/v1/auth/users` with the admin token, then sign in through the
  UI or `POST /api/v1/auth/login`. Session tokens are opaque, stored hashed,
  expire after `NEXUS_SESSION_TTL_HOURS` (default 12), can be revoked, and are
  subject to role gates and per-owner resource isolation (projects, workspace,
  chats/messages/streams, memory, workflows, proposals, approvals,
  terminal/orchestrator/agent runs, usage and budgets), with admin-only
  users/GitHub/MCP/backups/security endpoints and global configuration
  mutations; foreign resources return not-found/404.
- **CORS and security headers.** `NEXUS_CORS_ORIGINS` defaults to
  `http://127.0.0.1:5173,http://localhost:5173`; unknown origins are rejected
  and credentials are not allowed. The single-port build is same-origin and
  needs no CORS entry.
- **Previews work remotely.** The code workspace fetches previews with the
  bearer token and renders HTML in a script-free blob iframe with an injected
  strict CSP; SVG previews render as script-free blob images.

## Quick start on your LAN

On the runtime host (Termux or Linux), from the repository root:

```bash
cd runtime
export NEXUS_REMOTE_ACCESS=1
export NEXUS_ACCESS_TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(24))')"
export NEXUS_READ_TOKEN="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(24))')"   # optional
printf 'admin token: %s\n' "$NEXUS_ACCESS_TOKEN"
printf 'read token:  %s\n' "$NEXUS_READ_TOKEN"
export NEXUS_HOST=0.0.0.0
export NEXUS_PORT=8765
export NEXUS_FRONTEND_DIST="$(pwd)/../frontend/dist"   # build once: cd frontend && npm run build
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8765
# or with the CLI (uses the same env vars): .venv/bin/nexus-runtime start
```

Find the LAN address of the host (`ip addr`, `ifconfig`, or
`.venv/bin/python -c "import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(('8.8.8.8', 80)); print(s.getsockname()[0])"`).
From another device on the same network open `http://<LAN_IP>:8765`, then enter
the admin token under **Settings → Remote access token**. The token is stored in
that browser's localStorage and attached to JSON, SSE, and preview requests. For
day-to-day use, prefer creating an editor/viewer account and signing in.

Smoke checks from the second device (or via the LAN IP):

```bash
curl -i http://<LAN_IP>:8765/api/v1/health                              # 401
curl -s -H "Authorization: Bearer $NEXUS_ACCESS_TOKEN" http://<LAN_IP>:8765/api/v1/health   # 200
curl -s -H "Authorization: Bearer $NEXUS_READ_TOKEN" -X POST \
  -H 'Content-Type: application/json' -d '{"name":"blocked"}' http://<LAN_IP>:8765/api/v1/projects   # 403
```

### Automated LAN verification script (from a second device)

`scripts/verify-lan.py` is a standard-library-only Python 3 script (nothing to
`pip install`) that drives the whole remote boundary from another machine. Copy
the repository (or at least the script) to the second device, export the same
tokens used by the runtime, and run:

```bash
export NEXUS_ACCESS_TOKEN='<same admin token as the runtime>'
export NEXUS_READ_TOKEN='<same read token as the runtime>'   # if configured
python3 scripts/verify-lan.py --base-url http://<LAN_IP>:8765 --cleanup-users
```

It runs **79 checks** and exits non-zero on the first failure. Coverage includes
unauthenticated `401`, public auth status, SPA shell and CSP, security headers,
admin bearer and `X-Nexus-Token`, read-token read/write limits, CORS
rejection/allowance, temporary editor/viewer account creation and login,
admin-only gates (users, MCP, backups, security, GitHub requirements, router
settings, marketplace install, usage budgets, tool permissions), provider and
GitHub metadata redaction, owner-scoped project/workspace/memory/chat/workflow/
approval/usage/budget access, foreign-resource `404`/no-op deletion, and admin
session revocation plus re-login.

Options: `--admin-token` / `--read-token` instead of env vars, `--skip-spa` when
no built frontend is served, `--cors-origin http://<LAN_IP>:5173` to match a
remote Vite dev origin, `--keep-budgets` to keep temporary budgets, and
`--cleanup-users` to delete the temporary accounts. Projects, workspace files,
chats, workflows, and approvals created by the checks remain, so run it against
a **disposable runtime** (fresh `NEXUS_DATA_DIR` and `NEXUS_WORKSPACE_ROOT`).

For a real two-device test: start the remote runtime on this host with fresh data
directories, allow TCP 8765 on the trusted LAN, run the script from the second
device, then open `http://<LAN_IP>:8765` in that device's browser and sign in.
Record the script's summary plus the device names, OS versions, and browser
versions. The CI `e2e` job also runs this script over the runner's LAN address
against the built single-port SPA (79/79 in run 52107020206).

Firewalls: allow TCP 8765 only on trusted networks (Wi-Fi LAN or VPN). Termux
does not need root for ports above 1024. Android may show a battery/data warning
for background listeners.

## Verified evidence (2026-12-27)

All runs used fresh data/workspace directories on this host.

**Manual boundary run (22/22).** A runtime instance configured with
`NEXUS_REMOTE_ACCESS=1`, `NEXUS_HOST=0.0.0.0`, port `8788`, and both tokens was
exercised over `http://192.0.0.4:8788` (real non-loopback peer):

- SPA shell `200` with CSP; `/api/v1/auth/status` `200`; other APIs `401`
  without a token; `200` with admin or read tokens; read token `POST` `403`.
- Admin created editor and viewer accounts over LAN; editor login/session
  `/me`; editor could create a project but got `403` for admin-only provider
  and user-management mutations; viewer mutations `403` and another user's
  project `404`; session revocation made the old session `401`.
- CORS preflight rejected an unknown origin (`400`, no
  `Access-Control-Allow-Origin`) and allowed the configured dev origin.
- On the same instance, direct loopback stayed token-free while loopback with
  `X-Forwarded-For` was denied without a token and allowed with the admin token.

**Automated script run (79/79).** `scripts/verify-lan.py` was run from this host
against the LAN address `http://192.0.0.4:8788` and passed all 79 checks:
SPA/CSP, security headers, unauthenticated `401`, admin bearer and
`X-Nexus-Token`, read-only token limits, CORS reject/allow, temporary
editor/viewer account creation and login, admin-only gates, metadata
redaction, owner-scoped projects/workspace/memory/chats/messages/workflows/
approvals/usage/budgets, foreign-resource `404`/no-op deletion, and session
revocation plus re-login. The CI `e2e` job runs the same script over the
runner's LAN address against the built single-port SPA; it passed **79/79 in
GitHub Actions run 52107020206** (all four CI jobs succeeded).

Backend unit tests cover forwarded-header loopback requests with remote mode
on/off, `NEXUS_DISABLE_LOOPBACK_BYPASS=1`, and IPv4-mapped loopback peers. The
resource-level ownership enforcement behind the role gates is covered by the
8-test `runtime/tests/test_resource_ownership.py` suite (projects, workspace,
memory, chats/messages/streams, workflows/runs, proposals, approvals, terminal
and orchestrator records, usage/budgets, admin-only surfaces, redaction, and
migration 008 backfill).

Still unverified: two physical devices, phone hotspot/client isolation quirks,
and any public-internet exposure. Run `scripts/verify-lan.py` from the second
device and record its output plus the device and browser details.

## Reverse proxy / HTTPS deployments

The runtime does not terminate TLS. For access outside a trusted LAN, use a VPN
(WireGuard/Tailscale), an SSH tunnel, or an HTTPS reverse proxy. Never forward
the raw HTTP port from the internet.

### Same-host reverse proxy (nginx/Caddy on the runtime host)

Because the proxy connects from `127.0.0.1`, two protections matter:

1. Ensure the proxy sends forwarding headers (most do by default) so clients
   are seen as remote and require a bearer token.
2. **Recommended:** set `NEXUS_DISABLE_LOOPBACK_BYPASS=1` on the runtime so even
   a proxy that strips those headers cannot act as local admin. Every request,
   including from the host's own browser, must then present a valid token.

Also keep remote mode enabled with a strong token (`NEXUS_REMOTE_ACCESS=1`,
`NEXUS_ACCESS_TOKEN=...`, bind `127.0.0.1` is fine) and preserve the
`Authorization` header. Example nginx:

```nginx
server {
    listen 443 ssl;
    server_name nexus.example.internal;
    # ssl_certificate / ssl_certificate_key ...

    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_buffering off;   # SSE chat/terminal streams
    }
}
```

Caddy sets `X-Forwarded-For`/`X-Forwarded-Proto` automatically:

```
nexus.example.internal {
    reverse_proxy 127.0.0.1:8765
}
```

Uvicorn trusts proxy headers only from loopback by default; do not start it
with `--forwarded-allow-ips '*'`.

### SSH tunnel (no reverse proxy)

```bash
# on the client: forwards local 8765 to the host's loopback runtime
ssh -N -L 8765:127.0.0.1:8765 user@runtime-host
```

Then browse `http://127.0.0.1:8765` on the client. The runtime sees the SSH
connection as loopback, so this relies on SSH authentication instead of the
NEXUS token; only use it with accounts you trust.

## Remote development with Vite

For remote UI work, either serve the built SPA from the runtime (single-port,
recommended) or run Vite with `--host` and add its origin to
`NEXUS_CORS_ORIGINS`, e.g.
`NEXUS_CORS_ORIGINS=http://192.0.0.4:5173,http://127.0.0.1:5173`. The dev server
has no authentication of its own; never expose Vite beyond a trusted network.

## Limitations

- Two physical devices have not been tested; run `scripts/verify-lan.py` and
  the smoke checks above from the second device before relying on it.
- No built-in TLS, relay, or tunnel (`tls_tunnels_and_relay` is not
  implemented).
- Tokens are long-lived bearer secrets: rotate by changing the environment and
  restarting the runtime; there is no per-token revocation list. Prefer
  revocable user sessions for people.
- The admin token bypasses account roles and owns everything.
- Rate limiting is per client IP; CORS is an origin allow-list, not an
  authentication control.
- Static assets and the SPA shell are intentionally public; do not put secrets
  in the frontend bundle.
