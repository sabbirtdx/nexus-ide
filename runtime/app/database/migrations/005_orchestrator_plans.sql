CREATE TABLE IF NOT EXISTS orchestrator_plans (
    id TEXT PRIMARY KEY,
    summary TEXT NOT NULL,
    user_prompt TEXT NOT NULL,
    execution_policy TEXT NOT NULL CHECK (execution_policy = 'read_only_plan'),
    status TEXT NOT NULL CHECK (status IN ('awaiting_approval', 'approved', 'cancelled')),
    model_provider TEXT NOT NULL,
    model_name TEXT NOT NULL,
    topological_order TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orchestrator_plan_nodes (
    plan_id TEXT NOT NULL REFERENCES orchestrator_plans(id) ON DELETE CASCADE,
    node_id TEXT NOT NULL,
    role TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    depends_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status = 'planned'),
    execution_enabled INTEGER NOT NULL DEFAULT 0 CHECK (execution_enabled = 0),
    position INTEGER NOT NULL,
    PRIMARY KEY (plan_id, node_id)
);

CREATE TABLE IF NOT EXISTS orchestrator_plan_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL REFERENCES orchestrator_plans(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orchestrator_plans_created
    ON orchestrator_plans(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orchestrator_plan_nodes_order
    ON orchestrator_plan_nodes(plan_id, position);
CREATE INDEX IF NOT EXISTS idx_orchestrator_plan_events
    ON orchestrator_plan_events(plan_id, id);
