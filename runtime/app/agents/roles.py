"""Specialist agent role catalog."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AgentRole:
    id: str
    name: str
    description: str
    task_type: str
    can_propose_files: bool
    focus: str


AGENT_ROLES: dict[str, AgentRole] = {
    "architect": AgentRole(
        id="architect",
        name="Architect Agent",
        description="Analyzes requirements and defines a pragmatic, local-first architecture.",
        task_type="architecture",
        can_propose_files=False,
        focus="Break the goal into components, interfaces, data flow, risks, and concrete implementation guidance.",
    ),
    "planner": AgentRole(
        id="planner",
        name="Planner Agent",
        description="Turns a goal into an ordered, dependency-aware implementation plan.",
        task_type="planning",
        can_propose_files=False,
        focus="Identify milestones, dependencies, acceptance criteria, and unknown assumptions.",
    ),
    "frontend": AgentRole(
        id="frontend",
        name="Frontend Agent",
        description="Implements responsive, accessible interface code and client-side logic.",
        task_type="coding",
        can_propose_files=True,
        focus="Produce complete, self-contained file changes that match existing project conventions.",
    ),
    "backend": AgentRole(
        id="backend",
        name="Backend Agent",
        description="Implements APIs, services, validation, and persistence logic.",
        task_type="coding",
        can_propose_files=True,
        focus="Produce complete, secure, testable backend file changes that match existing patterns.",
    ),
    "database": AgentRole(
        id="database",
        name="Database Agent",
        description="Designs schemas, migrations, queries, and data integrity safeguards.",
        task_type="coding",
        can_propose_files=True,
        focus="Produce safe schema or migration changes and explain data safety considerations.",
    ),
    "research": AgentRole(
        id="research",
        name="Research Agent",
        description="Investigates options, trade-offs, and unknowns using available project context.",
        task_type="research",
        can_propose_files=False,
        focus="Separate verified facts from assumptions and cite exact project files when referenced.",
    ),
    "security": AgentRole(
        id="security",
        name="Security Agent",
        description="Reviews designs and code for security risks and missing controls.",
        task_type="security",
        can_propose_files=False,
        focus="Look for injection, path traversal, secret exposure, authorization gaps, and unsafe defaults.",
    ),
    "qa": AgentRole(
        id="qa",
        name="QA Agent",
        description="Defines verification steps and reviews whether acceptance criteria can be proven.",
        task_type="qa",
        can_propose_files=False,
        focus="List concrete test cases and verification commands. Mark anything not executed as not_tested.",
    ),
    "reviewer": AgentRole(
        id="reviewer",
        name="Code Reviewer Agent",
        description="Independently reviews proposals, findings, and risks before the user applies changes.",
        task_type="review",
        can_propose_files=False,
        focus="Provide an independent verdict with specific, actionable findings.",
    ),
    "devops": AgentRole(
        id="devops",
        name="DevOps Agent",
        description="Prepares CI, build, packaging, and local deployment configuration without deploying.",
        task_type="coding",
        can_propose_files=True,
        focus="Never deploy, push, or publish. Produce local configuration files and document required approvals.",
    ),
}

ROLE_ORDER: tuple[str, ...] = tuple(AGENT_ROLES.keys())


def get_role(role_id: str) -> AgentRole:
    try:
        return AGENT_ROLES[role_id]
    except KeyError as exc:
        raise ValueError(f"Unknown agent role: {role_id}") from exc
