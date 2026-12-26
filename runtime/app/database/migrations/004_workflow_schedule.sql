-- Optional interval schedule for reusable workflows.

ALTER TABLE workflows ADD COLUMN schedule_json TEXT NOT NULL DEFAULT '{}';
