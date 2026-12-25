CREATE TABLE code_proposals (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    path TEXT NOT NULL CHECK(length(path) BETWEEN 1 AND 500),
    original_sha256 TEXT,
    original_content TEXT NOT NULL,
    proposed_content TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN (
        'pending', 'approved', 'applied', 'rejected', 'conflict'
    )),
    applied_sha256 TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE INDEX idx_code_proposals_task_created
    ON code_proposals(task_id, created_at, id);
CREATE INDEX idx_code_proposals_project_status
    ON code_proposals(project_id, status, updated_at);
