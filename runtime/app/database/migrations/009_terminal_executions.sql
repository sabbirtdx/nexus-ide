CREATE TABLE IF NOT EXISTS terminal_executions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    command_argv TEXT NOT NULL,
    display_command TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'pending', 'approved', 'running', 'succeeded', 'failed', 'cancelled', 'blocked'
    )),
    exit_code INTEGER,
    output TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);
CREATE TABLE IF NOT EXISTS terminal_execution_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id TEXT NOT NULL REFERENCES terminal_executions(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_terminal_executions_project_created
    ON terminal_executions(project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_terminal_execution_events
    ON terminal_execution_events(execution_id, id);
