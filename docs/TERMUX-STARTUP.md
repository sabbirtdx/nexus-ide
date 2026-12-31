# NEXUS IDE on Android Termux

This guide covers the **local development website**. It does not deploy NEXUS IDE to the internet and does not install a native Android app.

## Requirements

- A current Termux installation.
- Python 3.11 or newer.
- Node.js 22.12 or newer and npm.
- git, curl, setsid, ps, awk, sed, and seq.
- Keep the repository inside Termux's private home directory.

Install the packages:

```bash
pkg update -y
pkg install -y git python nodejs-lts curl util-linux procps coreutils gawk sed clang rust openssl libffi
```

Check the installed versions before continuing:

```bash
python --version
node --version
npm --version
command -v setsid
```

## Clone, install and start

After installing the prerequisites above, run this single command:

```bash
git clone https://github.com/sabbirtdx/NEXUS-IDE.git && cd NEXUS-IDE && bash scripts/setup-local.sh
```

The setup script checks the Python/Node versions and required shell utilities, creates `runtime/.venv` if needed, installs the Python runtime, runs `npm ci` from the committed lockfile, and starts both local services. It is safe to rerun to repair/update the local dependency environments; it does not delete projects, credentials or the NEXUS data directory.

The runtime's Python package includes cryptography. Android may need to compile native dependencies; the clang, rust, openssl, and libffi packages above provide common build prerequisites. Package availability and build behavior can vary by Termux repository version.

## Open the website

Open this address in the browser on the same phone:

**http://127.0.0.1:5173/**

The frontend development server uses Vite HMR. The Python API listens on **http://127.0.0.1:8765**. Both services bind to loopback only.

Keep the Termux session and background processes alive while using the site. Android battery/background restrictions may stop Termux if the OS reclaims it.


## Verify that chat works

Starting the two servers confirms only that the local UI and API processes started. It does **not** prove that an AI provider is connected.

1. Open `http://127.0.0.1:5173/` on the same phone.
2. Open **Models** and configure at least one provider you control. For Ollama, the Ollama service must also be running and have a model downloaded. For hosted providers, add your own API key and enable any required fee/paid-use setting deliberately.
3. Return to **Chat**, create a new chat, keep **Automatic (Model Router)** selected, and choose **Free** mode for a free-only test.
4. Send: `Reply with exactly NEXUS_CHAT_OK and nothing else.`
5. A successful test is an assistant reply containing exactly `NEXUS_CHAT_OK`. If it fails, open the Models provider test and inspect `.nexus-dev-logs/backend.log`; do not paste API keys into logs or chat.

To test the streaming path, send a second short message and confirm that the response appears progressively. A successful page load alone is not a successful chat test.

## First autonomous website task

After configuring a working provider, create a project/workspace and ask NEXUS:

> Build a responsive, modern business website for a fictional brand named Northstar Studio. First inspect the workspace and create a short implementation plan. Then have the frontend and backend agents coordinate through the orchestrator, agree on file ownership before editing, and implement the website in small reviewable changes. Add accessible responsive navigation, a home page, services page, contact form UI, and a consistent black-and-white visual system. Run the available tests and production build, fix any failures, and show me the preview URL and changed-file summary. Do not deploy, create cloud resources, or spend money without asking me first.

The prompt requests an in-workspace build and test. It does not imply that cloud deployment is available or authorized.

## Vercel deployment status

The current branch does not yet include a verified Vercel project-creation/deployment adapter. NEXUS can be run locally and its source can be published to GitHub, but a Vercel live URL cannot be promised from this setup guide. A future Vercel integration must use the user's own Vercel account/token, store credentials securely, show the target project and environment, and require explicit approval before creating or deploying anything. Never put a Vercel token in source code or commit it.

## Stop

```bash
bash scripts/stop-local.sh
```

Logs are kept in .nexus-dev-logs/:

- backend.log
- frontend.log

## Troubleshooting

- **uvicorn is missing:** run runtime/.venv/bin/pip install -e runtime from the repository root.
- **Vite is missing:** run (cd frontend && npm ci) from the repository root.
- **setsid is required:** install util-linux, then check command -v setsid.
- **Process-group options are unavailable:** install procps and check ps -eo pgid=,stat=.
- **Port already in use:** inspect the process using port 8765 or 5173; do not delete PID metadata blindly.
- **Python package build fails:** keep the complete pip error output. Do not remove cryptography or bypass the dependency declaration to force startup.
- **Terminal says BLOCKED ON THIS HOST:** the secure command terminal requires bubblewrap and Linux user namespaces. Termux does not currently provide the supported sandbox path. NEXUS deliberately does not run terminal commands directly on the Android host as a fallback.

## Security and scope

- The development servers bind to 127.0.0.1, not 0.0.0.0.
- Keep API credentials inside the local NEXUS settings; never commit secrets.
- Do not expose the runtime port through public tunneling.
- This guide starts the website and local API only. It does not run the final integrated test suite.
