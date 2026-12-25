ALTER TABLE orchestrator_plans ADD COLUMN project_id TEXT REFERENCES projects(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS idx_orchestrator_plans_project ON orchestrator_plans(project_id);
