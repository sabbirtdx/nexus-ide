ALTER TABLE orchestrator_runs
ADD COLUMN attempt INTEGER NOT NULL DEFAULT 1 CHECK(attempt >= 1);
