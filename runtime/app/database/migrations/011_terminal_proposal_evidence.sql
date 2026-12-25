ALTER TABLE terminal_executions
ADD COLUMN proposal_id TEXT REFERENCES code_proposals(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_terminal_executions_proposal_created
    ON terminal_executions(proposal_id, created_at DESC);
