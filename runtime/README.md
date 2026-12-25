# NEXUS IDE Local Runtime

The runtime is the local application boundary between the browser workspace and future project, provider, orchestration, and agent modules.

## Current implementation

- FastAPI application with versioned API routes.
- Loopback-only default server binding.
- Host-header validation.
- Restricted CORS for the local Vite development origin.
- Health and runtime-status endpoints.
- Basic API contract tests.

This is an initial runtime foundation, not a completed AI engine. It does not yet execute prompts, access project files, run terminal commands, connect model providers, or create agents.

## Requirements

- Python 3.11 or newer
- pip

## Setup

From the repository root:

```bash
cd runtime
python -m venv .venv
```

Activate the environment:

Linux / macOS / Termux:

```bash
source .venv/bin/activate
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Install the runtime and development dependencies:

```bash
python -m pip install -e ".[dev]"
```

## Run

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8765
```

The API is intentionally bound to loopback. Do not expose it to a LAN or the public internet. Remote access requires a separately designed authenticated gateway and explicit security review.

## API

- `GET /api/v1/health`
- `GET /api/v1/runtime/status`
- `GET /api/v1/capabilities`

Interactive API documentation is available at `/docs` while the local runtime is running.

## Tests

```bash
pytest
```

Tests must be run in the target environment before any build or runtime claim is made.
