CREATE TABLE IF NOT EXISTS plugins (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL,
    manifest_json TEXT NOT NULL,
    mcp_server_id TEXT,
    status TEXT NOT NULL DEFAULT 'installed' CHECK (status IN ('installed', 'disabled')),
    installed_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
