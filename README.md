<div align="center">

<a href="https://www.youtube.com/@nusuaiofficial">
  <img src="assets/sabbir-premium-banner.svg" alt="NEXUS IDE — Sabbir, Founder and Developer" width="100%" />
</a>

# ◈ NEXUS IDE

### ONE PROMPT. A COLLABORATIVE AI DEVELOPMENT TEAM.

**A free-first · open-source · terminal-first · local-first AI development platform concept**

[![Blueprint](https://img.shields.io/badge/STATUS-BLUEPRINT-8B5CF6?style=for-the-badge)](https://github.com/sabbirtdx/nexus-ide)
[![License](https://img.shields.io/badge/LICENSE-Apache--2.0-22C55E?style=for-the-badge)](LICENSE)
[![Open Source](https://img.shields.io/badge/PHILOSOPHY-OPEN%20SOURCE-06B6D4?style=for-the-badge)](LICENSE)
[![Local First](https://img.shields.io/badge/APPROACH-LOCAL--FIRST-F97316?style=for-the-badge)](docs/PROJECT-REPORT.md)

[Master Plan](MASTER-PLAN.md) · [Project Report](docs/PROJECT-REPORT.md) · [Frontend Starter](frontend/README.md) · [License](LICENSE) · [YouTube](https://www.youtube.com/@nusuaiofficial)

**Plan → Coordinate → Build → Test → Review → Improve**

</div>

---

> [!IMPORTANT]
> **Current status: early implementation foundation.** The repository now contains a monochrome React workspace shell, a loopback-only FastAPI runtime foundation, live runtime health checks, and a SQLite-backed local project registry. The complete AI orchestration, model routing, agent execution, terminal, editor operations, integrations, and release packaging are not implemented yet. Every capability must be judged by its current implementation and test evidence.

## ✦ What is NEXUS IDE?

NEXUS IDE is a proposed AI-powered development environment designed around one simple idea: describe the outcome you want, and a coordinated AI team helps plan, implement, test, and review the work.

The long-term vision is a terminal-first, local-first platform with a responsive browser workspace. Users should be able to connect eligible hosted or local models, inspect every meaningful action, and retain control over their code, credentials, budget, and deployments.

## ◈ The intended workflow

```mermaid
flowchart TD
    A["Start NEXUS from terminal"] --> B["Local runtime and health checks"]
    B --> C["Open responsive workspace"]
    C --> D["Describe the task"]
    D --> E["Planner creates task graph"]
    E --> F["Policy-aware model router"]
    F --> G["Specialist AI agents"]
    G --> H["Scoped project workspaces"]
    H --> I["Tests, review and evidence"]
    I --> J["User reviews and approves"]
    J --> K["Final report"]
```

## ✧ Design principles

| Principle | What it means |
|---|---|
| 🆓 **Free-first** | Core software should not require a mandatory subscription. Paid provider usage stays opt-in. |
| 🌐 **Open source** | Architecture, source, decisions, and contribution process should be transparent. |
| 🏠 **Local-first** | Core orchestration and project data should run on infrastructure controlled by the user. |
| 🔌 **Provider-neutral** | Hosted APIs and compatible local models can be connected through adapters. |
| 🧾 **Evidence-based** | Completed, failed, blocked, and untested work must be reported distinctly. |
| 🛡️ **Human-controlled** | Sensitive, destructive, paid, and externally visible actions require policy checks and approval. |
| 📱 **Responsive** | The planned workspace should adapt to phones, tablets, and desktop screens. |

## 🚀 Planned capability map

Every item below is part of the product vision. Nothing in this table should be interpreted as implemented functionality.

| Area | Planned capabilities |
|---|---|
| Terminal runtime | Install, start, stop, restart, status, logs, diagnostics |
| Browser workspace | Project dashboard, editor, terminal, preview, activity |
| AI orchestration | Prompt analysis, task graph, model routing, agent coordination |
| Specialist agents | Architecture, frontend, backend, research, security, QA, DevOps |
| Model providers | OpenAI, Anthropic, Google, OpenRouter, DeepSeek, Groq, Ollama, compatible APIs |
| Project memory | Context, decisions, task history, codebase indexing |
| Execution | Scoped workspaces, command controls, tests, build evidence |
| Integrations | GitHub, Cloudflare, Firebase, and extensible connectors |
| Remote access | Optional secure tunnel adapter |
| Governance | Token usage, budgets, permissions, audit trail, stop control |

## 🧠 Model and agent strategy

The proposed model router should select an eligible model based on task type, reasoning and coding capability, tool support, context size, latency, reliability, provider quotas, and user-defined budget.

Specialist agents should be created only when a task needs them. Each agent should receive a clear task contract, scoped permissions, relevant project context, and an isolated work area. An integration stage should detect conflicting changes before they are combined.

**No fake progress:** if a test was not run, report `Not Tested`. If a command fails, preserve the failure. Never invent a successful build, deployment, or completed task.

> Third-party model APIs may have their own pricing, quotas, terms, and data policies. Open-source NEXUS software does not make those services free or unlimited.

## 🏗️ Proposed architecture

| Component | Responsibility |
|---|---|
| Web client | Responsive project workspace |
| Local API | Authenticated application boundary |
| Orchestrator | Task lifecycle and coordination |
| Planner | Dependency-aware task graph |
| Model adapters | Hosted and local model communication |
| Agent runtime | Specialist execution and collaboration |
| Workspace manager | Scoped files and command execution |
| Memory engine | Searchable project context |
| Policy layer | Permissions, budgets, approvals, audit events |
| Tunnel adapter | Optional remote browser access |

For the detailed architecture, constraints, user journey, roadmap, and security requirements, read the **[NEXUS IDE Project & Architecture Report](docs/PROJECT-REPORT.md)**.

## 🔐 Security commitments

- Never commit API keys, passwords, tokens, or private user data.
- Protect credentials at rest where supported and mask them in logs.
- Apply least-privilege permissions to agents and integrations.
- Keep meaningful tool and workspace actions auditable.
- Require approval for destructive operations and production deployments.
- Gate paid usage behind explicit user policy and budget limits.
- Provide a global stop mechanism for running work.
- Treat repository files and tool output as untrusted input.

## 🗺️ Roadmap

| Phase | Focus | Required evidence |
|---|---|---|
| 0 | Repository foundation, documentation, license, threat model | Reviewed project foundation |
| 1 | CLI, local runtime, health checks, responsive shell | Reproducible install/start/stop tests |
| 2 | Provider adapters and budget-aware routing | Provider contract and routing tests |
| 3 | Planner, task graph, agent lifecycle, memory | Traceable multi-agent workflow |
| 4 | Workspace isolation, editor, terminal, preview | Execution and file-conflict tests |
| 5 | Independent review and validation reports | Reproducible test evidence |
| 6 | GitHub and infrastructure connectors | Permission and integration tests |
| 7 | Secure remote access and platform hardening | Security-reviewed release |

## 📁 Repository structure

```text
nexus-ide/
├── assets/
├── docs/
├── frontend/
│   └── src/
│       ├── components/
│       ├── hooks/
│       ├── pages/
│       └── services/
├── runtime/
│   ├── app/
│   │   ├── api/
│   │   ├── core/
│   │   ├── database/
│   │   └── projects/
│   └── tests/
├── .github/workflows/
├── LICENSE
├── MASTER-PLAN.md
└── README.md
```

## 📌 Current repository status

| Item | Status |
|---|---|
| Product vision and README | Documented |
| Architecture report | Documented |
| Branding assets | Added |
| Apache License 2.0 | Added |
| Monochrome frontend foundation | Implemented in feature branch; build validation pending |
| FastAPI local runtime + health endpoints | Implemented; runtime tests in CI passed before project-registry expansion |
| SQLite project registry + isolated workspace creation | Implemented in feature branch; latest CI validation pending |
| Frontend build / full end-to-end runtime | Not yet verified / incomplete |

## 🤝 Contributions

The project is currently at the documentation and blueprint stage. Before implementation begins, substantial proposals should include the problem, intended behavior, security implications, platform constraints, and a way to verify the result.

## 📜 License

NEXUS IDE is licensed under the **Apache License 2.0**. See [LICENSE](LICENSE) for the complete terms.

Copyright © 2026 Sabbir. The license applies to the work covered by its notices; it does not grant rights to third-party trademarks or materials.

---

<div align="center">

### ◈ NEXUS IDE

**One prompt. A coordinated development team.**

Designed with purpose by **SABBIR** · Founder & Developer

[YouTube Channel](https://www.youtube.com/@nusuaiofficial) · [GitHub Repository](https://github.com/sabbirtdx/nexus-ide)

<sub>Made with care for open, user-controlled software development.</sub>

</div>
