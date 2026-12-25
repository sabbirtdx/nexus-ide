# NEXUS IDE Frontend

React + TypeScript + Vite browser workspace.

## Implemented foundation

- Chat-first home screen with honest preview-only prompt behavior.
- Separate navigation routes for the planned product areas.
- Animated, collapsible desktop sidebar and responsive mobile drawer.
- Strict monochrome Light / Dark / System theme.
- Responsive layouts, keyboard navigation shortcut, and reduced-motion support.
- Live local runtime health polling.
- Projects page connected to the local project registry API.
- Project workspace route with bounded file browsing, UTF-8 code editing, and explicit save review.
- Hash-guarded atomic saves that reject stale versions rather than overwriting external changes.

## Run

Requires Node.js 20+.

```bash
npm install
npm run dev
npm run build
```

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

The Projects page uses the local API to create and list projects. Project directories are created under the runtime's local workspace root.

## Not implemented yet

The following areas remain planned or in progress and must not be represented as working features:

- AI provider adapters and model inference
- Model routing and orchestration
- Specialist agent execution
- AI agent file writes, file deletion, and terminal execution
- Workflow execution
- MCP tools and external connections
- Memory, usage accounting, and backup
