-- Track workflow run state updates for scheduling and history ordering.

ALTER TABLE workflow_runs ADD COLUMN updated_at TEXT NOT NULL DEFAULT '';
