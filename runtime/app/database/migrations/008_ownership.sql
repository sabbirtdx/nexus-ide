-- Per-user ownership for chats, workflows, and approval requests.
-- Legacy unowned rows remain admin/local-only until explicitly reassigned.

ALTER TABLE chats ADD COLUMN owner_id TEXT REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE workflows ADD COLUMN owner_id TEXT REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE approvals ADD COLUMN owner_id TEXT REFERENCES users(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_chats_owner ON chats(owner_id);
CREATE INDEX IF NOT EXISTS idx_workflows_owner ON workflows(owner_id);
CREATE INDEX IF NOT EXISTS idx_approvals_owner ON approvals(owner_id);

UPDATE chats
SET owner_id = (SELECT projects.owner_id FROM projects WHERE projects.id = chats.project_id)
WHERE project_id IS NOT NULL;

UPDATE workflows
SET owner_id = (SELECT projects.owner_id FROM projects WHERE projects.id = workflows.project_id)
WHERE project_id IS NOT NULL;

UPDATE approvals
SET owner_id = (SELECT projects.owner_id FROM projects WHERE projects.id = approvals.subject_id)
WHERE kind IN ('terminal_command', 'terminal_interactive', 'file_delete', 'file_rename');

UPDATE approvals
SET owner_id = (
    SELECT projects.owner_id
    FROM proposals
    JOIN projects ON projects.id = proposals.project_id
    WHERE proposals.id = approvals.subject_id
)
WHERE kind = 'proposal_apply';

UPDATE approvals
SET owner_id = (
    SELECT COALESCE(workflows.owner_id, projects.owner_id)
    FROM workflow_runs
    JOIN workflows ON workflows.id = workflow_runs.workflow_id
    LEFT JOIN projects ON projects.id = workflows.project_id
    WHERE workflow_runs.id = approvals.subject_id
)
WHERE kind = 'workflow_gate';

UPDATE approvals
SET owner_id = (
    SELECT projects.owner_id
    FROM task_runs
    JOIN projects ON projects.id = task_runs.project_id
    WHERE task_runs.id = approvals.subject_id
)
WHERE kind = 'run_execute';
