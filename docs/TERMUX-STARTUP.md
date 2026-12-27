# NEXUS IDE — Termux (Android) Local Development Startup

Run the complete NEXUS IDE website (FastAPI runtime + Vite React frontend with HMR)
on an Android phone through Termux. Everything here is **local-only** (loopback
`127.0.0.1`); no production system or production database is touched — the runtime
stores its data under `~/.nexus-ide/` (`nexus.sqlite3`, `workspaces/`).

## 1. Prerequisites (one-time)

Already verified on this device: Python 3.14 in `runtime/.venv`, Node.js 24,
`frontend/node_modules`. To install from scratch on a fresh Termux:

```bash
pkg update && pkg install -y python nodejs-lts
cd /data/data/com.termux/files/home/nexus-ide

# Backend (FastAPI + uvicorn in a venv)
cd runtime
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cd ..

# Frontend (Vite + React)
cd frontend
npm install
cd ..
```

## 2. Single startup command

```bash
cd /data/data/com.termux/files/home/nexus-ide && bash scripts/start-local.sh
```

The script:
- starts the backend: `runtime/.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765` (cwd `runtime/`),
- starts the frontend dev server: `vite --host 127.0.0.1 --port 5173` (cwd `frontend/`), HMR enabled,
- waits until `http://127.0.0.1:8765/api/v1/health` and `http://127.0.0.1:5173/` answer,
- logs to `.nexus-dev-logs/backend.log` and `.nexus-dev-logs/frontend.log`,
- is safe to re-run (stops a previous instance first).

It uses `setsid nohup`, so both servers keep running after you close the Termux session.

## 3. Open the website

Open in your Android browser:

```
http://127.0.0.1:5173
```

- Backend API: `http://127.0.0.1:8765/api/v1/...` (health: `http://127.0.0.1:8765/api/v1/health`)
- API docs (OpenAPI): `http://127.0.0.1:8765/openapi.json`
- The frontend calls the runtime at `http://127.0.0.1:8765` by default
  (`frontend/src/services/api.ts`), and the runtime's default CORS allow-list
  includes `http://127.0.0.1:5173`, so no extra configuration is needed.
- Override the runtime origin if you change ports:
  `VITE_NEXUS_RUNTIME_ORIGIN=http://127.0.0.1:PORT` before starting Vite.

## 3b. Single-port mode (production bundle, no Vite)

After `cd frontend && node node_modules/vite/bin/vite.js build`, the runtime serves the
built website itself at **http://127.0.0.1:8765** (SPA fallback for deep links/refresh,
hashed assets cached, strict CSP on the shell, unknown assets return JSON 404). Set
`NEXUS_FRONTEND_DIST=/path/to/dist` to serve a different bundle. The API stays at
`/api/v1/...` on the same origin, so the frontend's default runtime origin already
matches. Use the Vite dev server (section 2/3) when you want HMR.

## 4. HMR (live reload)

Vite dev server is used (not the production build), so editing any file under
`frontend/src/` updates the page in the browser immediately. The HMR client is
served at `http://127.0.0.1:5173/@vite/client`. Backend code changes require a
restart (`bash scripts/stop-local.sh && bash scripts/start-local.sh`).

## 5. Stop the servers

```bash
cd /data/data/com.termux/files/home/nexus-ide && bash scripts/stop-local.sh
```

(Log files are kept in `.nexus-dev-logs/`; git-ignored.)

## 6. Alternative manual commands (without the script)

```bash
# Terminal 1 — backend
cd /data/data/com.termux/files/home/nexus-ide/runtime
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765

# Terminal 2 — frontend (HMR)
cd /data/data/com.termux/files/home/nexus-ide/frontend
node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5173
```

## 7. Test commands

```bash
# Backend: 188 pass + 8 bwrap-skipped on this host (196/196 in Linux CI, run 52107020206), 33 modules
cd /data/data/com.termux/files/home/nexus-ide/runtime && .venv/bin/python -m pytest -q

# Frontend: 74 tests, 10 files (includes route smoke for every top-level page)
cd /data/data/com.termux/files/home/nexus-ide/frontend
node node_modules/typescript/bin/tsc -b
node node_modules/vitest/vitest.mjs run
node node_modules/vite/bin/vite.js build
```

## 8. Optional: remote access / tunnel (only if you need off-device access)

Local loopback is the default and safest option. If you must reach the site from
another device, do **not** expose Vite or raw uvicorn directly without authentication:

- **Runtime remote mode (built-in):** set `NEXUS_REMOTE_ACCESS=1`,
  `NEXUS_ACCESS_TOKEN=<random>`, `NEXUS_READ_TOKEN=<random>` (see `runtime/README.md`
  "Remote Access"); host allow-list opens only when remote mode is enabled, and
  requests need the Bearer token (entered in Settings → Remote access token).
  Loopback requests carrying proxy forwarding headers are never auto-trusted;
  behind a same-host reverse proxy also set `NEXUS_DISABLE_LOOPBACK_BYPASS=1` so
  every request needs a token. No TLS is built in — see `docs/REMOTE-ACCESS.md`
  for LAN steps, reverse-proxy examples, and verified evidence. From a second
  device, run `python3 scripts/verify-lan.py --base-url http://<LAN_IP>:8765
  --cleanup-users` (standard library only) for 79 remote boundary/RBAC/ownership
  checks; it passed 79/79 on a LAN-IP socket here and in Linux CI run
  52107020206. Use disposable data/workspace dirs for the test run.
- **SSH reverse tunnel** through a server you control, e.g.
  `ssh -N -R 8080:127.0.0.1:5173 user@your-server` (then browse
  `http://127.0.0.1:8080` on that server; put HTTPS + auth in front of it).
- Avoid opening random public tunnels for the dev server: Vite dev/HMR has no
  authentication of its own. Never commit tokens, and stop the tunnel when done.

No public URL is created or assumed by these instructions.

## 9. Troubleshooting

| Symptom | Fix |
| --- | --- |
| `ERROR: runtime/.venv/bin/uvicorn is missing` | Run the backend install step in section 1. |
| `ERROR: frontend dependencies are missing` | Run `cd frontend && npm install`. |
| `Port already in use` | Re-run `bash scripts/start-local.sh` (stops old PIDs) or `bash scripts/stop-local.sh`, then check `ss -tlnp \| grep -E '5173\|8765'`. |
| Page opens but data fails to load | Confirm `curl http://127.0.0.1:8765/api/v1/health` returns `status: ok`; check `.nexus-dev-logs/backend.log`. If you changed ports, set `VITE_NEXUS_RUNTIME_ORIGIN`. |
| `Disallowed Host` / CORS error | Use `127.0.0.1` (not your LAN IP). LAN exposure requires the runtime remote-access env vars in section 8. |
| Frontend blank / 404 on `/` | Make sure Vite runs with cwd `frontend/` (the script does this). |
| Server died after closing Termux | Re-run the start command (it uses `setsid nohup`, but Android may still reclaim background processes; disable battery optimization for Termux). |
| HMR not updating | Hard-refresh the browser once, confirm `/@vite/client` returns 200, check `.nexus-dev-logs/frontend.log`. |

## 10. Environment limits on this host (honest)

- Terminal sandbox (one-shot + interactive PTY): **BLOCKED ON THIS HOST**
  (kernel refuses user namespaces on this Android kernel; `bubblewrap` cannot
  run). The page works, but real sandboxed commands need a supported Linux host.
  Linux CI run 52107020206 verifies 8 real bubblewrap tests (6 one-shot + 2
  real interactive PTY sessions, including PTY I/O, host isolation, natural
  exit + SSE close, and explicit close) inside the 196-test suite.
- Playwright browser E2E: not runnable here (`Unsupported platform: android`);
  specs + config are committed (`frontend/e2e`, 26 tests: shell, accounts/RBAC,
  all 20 routes, workspace authoring/preview flow, mobile drawer) and pass in the
  GitHub Actions `e2e` job on `ubuntu-latest` (run 52107020206), but cannot be
  executed on this host. The same job runs `scripts/verify-lan.py` over the
  runner's LAN address (79/79). Local route/page coverage is done by Vitest +
  jsdom smoke tests and live API checks.
- Live third-party model providers and remote MCP servers are configured in the
  UI but were only verified with mocked transports/loopback stubs here (no
  Ollama/LM Studio/remote MCP service on this host); GitHub read-only passed live
  checks (11/11) and GitHub writes remain mock-tested only.
