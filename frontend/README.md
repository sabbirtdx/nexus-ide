# NEXUS IDE Frontend

React + TypeScript + Vite browser workspace.

## Implemented

- Settings → Accounts & roles: sign in with a local account (role editor/viewer/admin), sign out, and (as admin) create, re-role, disable, or delete users.
- Chat-first workspace: new chat with SSE streaming through the model router, chat search, and chat history (21 page components on separate routes).
- Animated, collapsible desktop sidebar and responsive mobile drawer.
- Strict monochrome Light / Dark / System theme.
- Responsive layouts, keyboard navigation shortcut, and reduced-motion support.
- Live local runtime health polling.
- Projects registry and project workspace with bounded file browsing, UTF-8 code editing, and hash-guarded atomic saves that reject stale versions.
- Pages for agents, autonomous runs and tasks, workflows, terminal, marketplace, models, model router, connections, tools & MCP, usage & budgets, memory, security center, settings, and help.

## Run

Requires Node.js 20+.

```bash
npm install
npm run test
npm run dev
npm run build
```

`npm test` runs the Vitest suite (formatting helpers, API request/error mapping, shared UI components, an App route smoke test, syntax-highlighting/find-match helpers, the multi-tab code editor, the editor line-number gutter, the standalone diff viewer, the workspace page's tab/draft behavior, the credential-loaded script-free blob HTML/SVG preview, remote-access bearer-token handling, and the Terminal page's interactive session flow (approval → open → streamed output → input → close, plus blocked-sandbox disablement) plus the Marketplace page (catalog display, plugin_install approval flow, enable/disable/uninstall, scoped permission grant/revoke), the Settings accounts/roles section, and a malformed-catalog guard — 74 tests). `npm run build` type-checks with `tsc -b` and produces a production bundle with Vite — every route is lazy-loaded (React.lazy), so the initial chunk stays small (~287 kB) and each page ships as its own chunk. The scripts invoke `node` on the local `tsc`/`vite`/`vitest` binaries directly, so they also work on hosts where npm lifecycle PATH setup is limited (e.g. Termux).

The API origin is same-origin (`/api/v1`) in production builds, so the runtime-hosted single-port app (and an HTTPS reverse proxy in front of it) works on any host/port; under the Vite dev server it defaults to port 8765 on the same host, overridable with `VITE_NEXUS_RUNTIME_ORIGIN`.

Playwright browser E2E specs live in `e2e/` (`shell.spec.ts`, `accounts.spec.ts`, `routes.spec.ts`, `workspace-flow.spec.ts`, `mobile.spec.ts` — 26 tests) with `playwright.config.ts`, which starts the real runtime on `127.0.0.1:8799` against a fresh temporary data/workspace dir and serves the built `dist/` over the runtime's single-port hosting. Run them on a supported Linux desktop/CI runner (not Termux/Android, where Playwright aborts with `Unsupported platform: android`):

```bash
cd ../runtime && python3 -m pip install -e ".[dev]" && cd ../frontend
npm install
npx playwright install chromium
npm run build
npm run test:e2e
```

`.github/workflows/ci.yml` runs the same flow in its `e2e` job on `ubuntu-latest` and uploads the HTML report, traces, and failure screenshots as `playwright-artifacts`. Verified passing in GitHub Actions run 52107020206 (26/26 tests): shell/navigation/theme, accounts/RBAC, all 20 top-level routes, a real project→workspace→New file→edit→Save→blob iframe preview workflow, and mobile drawer navigation at 390×844. The same `e2e` job runs `scripts/verify-lan.py` against a remote-mode runtime over the runner's LAN address (79/79 checks in run 52107020206).

The development server binds to loopback by default. Use `npm run dev:network` only when you intentionally need LAN access and understand the exposure.

## Local runtime connection

The frontend checks:

`http://127.0.0.1:8765/api/v1/health`

Start the runtime from the repository root:

```bash
cd runtime
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Project directories are created under the runtime's local workspace root.

## Not implemented (in the product, listed honestly at `/api/v1/capabilities`)

- TLS tunnels / relays (bearer-token remote access is implemented: the runtime attaches the stored token to every request, and Settings → Remote access manages it)
- Git commit, push, and PR operations
- Cloud deploy integrations
- Full JavaScript/dev-server browser preview sandbox (a static, script-free HTML/SVG preview iframe is implemented)
- Desktop packaging
- Untrusted extension runtime (a local plugin marketplace is implemented: catalog manifests, approval-gated install, disabled MCP registration, per-subject permission grants — plugins never execute NEXUS code; see the Marketplace page)

UI pages for these areas render honest empty/unsupported states; they must not be represented as working features.
