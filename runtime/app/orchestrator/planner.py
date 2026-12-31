"""Deterministic task planning for autonomous runs (no model call required)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MODE_QUICK = "quick"
MODE_FULL = "full"
VALID_MODES = (MODE_QUICK, MODE_FULL)

FRONTEND_TERMS = (
    "frontend", "front-end", "front end", "ui", "ux", "react", "vue", "svelte", "css", "html",
    "page", "component", "layout", "responsive", "browser", "form", "button", "sidebar", "modal",
    "dashboard", "theme", "accessibility", "client", "website", "web app", "web application", "landing page",
)
BACKEND_TERMS = (
    "backend", "back-end", "back end", "api", "endpoint", "server", "fastapi", "flask", "django",
    "express", "auth", "authentication", "authorization", "login", "session", "service",
    "webhook", "integration", "upload", "download", "queue", "worker", "route", "rest", "graphql",
    "website", "web app", "web application", "full-stack", "full stack",
)
DATABASE_TERMS = (
    "database", "db", "schema", "migration", "sqlite", "postgres", "mysql", "sql", "table",
    "index", "query", "storage", "persist", "model", "orm", "seed",
)
SECURITY_TERMS = (
    "security", "auth", "login", "password", "token", "permission", "encrypt", "vulnerability",
    "csrf", "xss", "sanitize", "sandbox", "audit", "secret", "credential", "oauth", "rbac",
)
DEVOPS_TERMS = (
    "ci", "cd", "pipeline", "docker", "compose", "deploy", "deployment", "build", "release",
    "github action", "workflow", "packaging", "installer", "monitoring", "logging", "healthcheck",
)


@dataclass(slots=True)
class PlannedTask:
    key: str
    title: str
    description: str
    role: str
    depends_on: list[str] = field(default_factory=list)
    acceptance_criteria: list[str] = field(default_factory=list)


def _contains_any(goal_lower: str, terms: tuple[str, ...]) -> bool:
    for term in terms:
        if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", goal_lower):
            return True
    return False


def classify_goal(goal: str) -> dict[str, bool]:
    lowered = goal.lower()
    frontend = _contains_any(lowered, FRONTEND_TERMS)
    backend = _contains_any(lowered, BACKEND_TERMS)
    database = _contains_any(lowered, DATABASE_TERMS)
    security = _contains_any(lowered, SECURITY_TERMS)
    devops = _contains_any(lowered, DEVOPS_TERMS)
    return {
        "frontend": frontend,
        "backend": backend,
        "database": database,
        "security": security,
        "devops": devops,
    }


def _criteria(role: str, goal: str) -> list[str]:
    common = [
        "Result stays strictly within the stated goal and does not introduce unrelated changes.",
        "Any unverified item is explicitly marked as not tested.",
    ]
    if role in {"frontend", "backend", "database", "devops"}:
        return common + [
            "Every proposed file is complete and can be reviewed as a unified diff before applying.",
            "Proposed changes preserve existing behavior unless the goal requires changing it.",
        ]
    if role == "qa":
        return common + [
            "Acceptance criteria are mapped to concrete checks with honest status labels.",
        ]
    if role == "security":
        return common + [
            "Findings distinguish confirmed risks from speculative concerns.",
        ]
    if role == "reviewer":
        return common + [
            "Verdict is one of approve, needs_changes, or reject with specific reasons.",
        ]
    if role == "architect":
        return common + [
            "Architecture guidance names components, interfaces, data flow, and key risks.",
        ]
    return common + ["Output includes dependencies, milestones, and open assumptions."]


def _task(key: str, role: str, title: str, description: str, depends_on: list[str], goal: str) -> PlannedTask:
    return PlannedTask(
        key=key,
        title=title,
        description=description,
        role=role,
        depends_on=list(depends_on),
        acceptance_criteria=_criteria(role, goal),
    )


def build_plan(goal: str, mode: str = MODE_FULL) -> list[PlannedTask]:
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported run mode: {mode}")
    flags = classify_goal(goal)
    impls: list[PlannedTask] = []
    tasks: list[PlannedTask] = []

    if mode == MODE_FULL:
        tasks.append(
            _task(
                "plan",
                "planner",
                "Plan the implementation approach",
                "Break the user's goal into ordered milestones, dependencies, acceptance criteria, and assumptions. "
                "Do not propose files.",
                [],
                goal,
            )
        )
        tasks.append(
            _task(
                "arch",
                "architect",
                "Design the solution architecture",
                "Define the components, interfaces, data flow, risks, and implementation guidance needed for the goal. "
                "Prefer the project's existing conventions and local-first constraints. Do not propose files.",
                ["plan"],
                goal,
            )
        )
        base_deps = ["arch"]
        include_backend = flags["backend"] or not (flags["frontend"] or flags["database"] or flags["devops"])
        include_frontend = flags["frontend"]
        include_database = flags["database"]
        include_devops = flags["devops"]
        if not (include_frontend or include_database or include_devops):
            include_backend = True
        if include_backend:
            impls.append(
                _task(
                    "backend",
                    "backend",
                    "Implement backend changes",
                    "Implement the server-side portion of the goal following the architecture guidance. "
                    "Include validation, error handling, and security controls. Return complete files.",
                    base_deps,
                    goal,
                )
            )
        if include_frontend:
            impls.append(
                _task(
                    "frontend",
                    "frontend",
                    "Implement frontend changes",
                    "Implement the user-facing portion of the goal following existing UI conventions. "
                    "Keep the interface responsive, accessible, and consistent with the project's design language. Return complete files.",
                    base_deps,
                    goal,
                )
            )
        if include_database:
            impls.append(
                _task(
                    "database",
                    "database",
                    "Implement database changes",
                    "Implement schema, migration, or query changes required by the goal, preserving existing data. Return complete files.",
                    base_deps,
                    goal,
                )
            )
        if include_devops:
            impls.append(
                _task(
                    "devops",
                    "devops",
                    "Implement build or automation changes",
                    "Prepare CI, build, packaging, or local automation changes required by the goal. "
                    "Never deploy, publish, push, or commit. Return complete files.",
                    base_deps,
                    goal,
                )
            )
        tasks.extend(impls)
        review_deps = [task.key for task in impls]
        if flags["security"]:
            tasks.append(
                _task(
                    "security",
                    "security",
                    "Security review",
                    "Review the goal, design, and proposed implementation outputs for security risks and missing controls. "
                    "Identify concrete issues and recommended fixes. Do not propose files.",
                    list(review_deps),
                    goal,
                )
            )
        tasks.append(
            _task(
                "qa",
                "qa",
                "Define verification and test coverage",
                "Map the goal's acceptance criteria to concrete test cases and verification commands. "
                "List what can be verified automatically and mark anything unexecuted as not tested. Do not propose files.",
                list(review_deps),
                goal,
            )
        )
        final_deps = ["qa"] + (["security"] if flags["security"] else [])
        tasks.append(
            _task(
                "review",
                "reviewer",
                "Review overall quality and risks",
                "Independently review the plan, architecture, implementation summaries, QA plan, and any security findings. "
                "Provide an approve / needs_changes / reject verdict with specific findings. Do not propose files.",
                final_deps,
                goal,
            )
        )
        return tasks

    # Quick mode: minimal implementation + QA + review.
    include_frontend = flags["frontend"]
    include_backend = flags["backend"] or (not flags["frontend"] and not flags["database"] and not flags["devops"])
    if include_frontend and flags["backend"] is False and not (flags["database"] or flags["devops"]):
        include_backend = False
    if include_frontend:
        impls.append(
            _task(
                "frontend",
                "frontend",
                "Implement frontend changes",
                "Implement the user-facing portion of the goal directly, following existing project conventions. Return complete files.",
                [],
                goal,
            )
        )
    if include_backend:
        impls.append(
            _task(
                "backend",
                "backend",
                "Implement backend changes",
                "Implement the server-side portion of the goal directly, following existing project conventions. Return complete files.",
                [],
                goal,
            )
        )
    if flags["database"]:
        impls.append(
            _task(
                "database",
                "database",
                "Implement database changes",
                "Implement the schema or query changes required by the goal, preserving existing data. Return complete files.",
                [],
                goal,
            )
        )
    if flags["devops"]:
        impls.append(
            _task(
                "devops",
                "devops",
                "Implement build or automation changes",
                "Prepare CI, build, or packaging changes required by the goal. Never deploy or publish. Return complete files.",
                [],
                goal,
            )
        )
    tasks.extend(impls)
    impl_keys = [task.key for task in impls]
    tasks.append(
        _task(
            "qa",
            "qa",
            "Define verification and test coverage",
            "Map the goal's acceptance criteria to concrete checks and mark anything unexecuted as not tested. Do not propose files.",
            impl_keys,
            goal,
        )
    )
    tasks.append(
        _task(
            "review",
            "reviewer",
            "Review overall quality and risks",
            "Review the implementation summaries and QA plan. Give an approve / needs_changes / reject verdict with specific reasons. Do not propose files.",
            ["qa"],
            goal,
        )
    )
    return tasks
