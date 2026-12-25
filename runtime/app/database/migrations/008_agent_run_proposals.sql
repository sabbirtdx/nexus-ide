ALTER TABLE code_proposals RENAME TO code_proposals_legacy;

CREATE TABLE code_proposals (
    id TEXT PRIMARY KEY,
    task_id TEXT,
    run_id TEXT,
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
    CHECK (
        (task_id IS NOT NULL AND run_id IS NULL) OR
        (task_id IS NULL AND run_id IS NOT NULL)
    ),
    FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE,
    FOREIGN KEY(run_id) REFERENCES orchestrator_runs(id) ON DELETE CASCADE,
    FOREIGN KEY(project_id) REFERENCES projects(id) ON DELETE CASCADE
);

INSERT INTO code_proposals (
    id, task_id, run_id, project_id, path, original_sha256,
    original_content, proposed_content, status, applied_sha256, created_at, updated_at
)
SELECT id, task_id, NULL, project_id, path, original_sha256,
       original_content, proposed_content, status, applied_sha256, created_at, updated_at
FROM code_proposals_legacy;

DROP TABLE code_proposals_legacy;

CREATE INDEX idx_code_proposals_task_created
    ON code_proposals(task_id, created_at, id);
CREATE INDEX idx_code_proposals_run_created
    ON code_proposals(run_id, created_at, id);
CREATE INDEX idx_code_proposals_project_status
    ON code_proposals(project_id, status, updated_at);
