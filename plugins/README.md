# NEXUS plugin marketplace (local catalog)

This directory is the default local plugin catalog scanned by
`GET /api/v1/marketplace` (override the location with `NEXUS_PLUGIN_DIR`).

## Trust model

- **Local only.** There is no remote registry and no network install source.
- **Installing never executes plugin code.** An install consumes a single-use
  `plugin_install` approval (payload `{"plugin_id", "version", "manifest_sha256"}`), records the
  plugin in SQLite, and — if the manifest declares an `mcp` block — registers a
  **disabled** MCP server. Starting that server still requires the existing
  `mcp_connect` approval, and each tool call requires `mcp_tool_call`.
- **Permissions are explicit.** Declared `permissions` are *requests*; each
  grant is made per subject (agent role or project) through the tool
  permission broker and is attributed to the plugin via `scope`, so it can be
  listed and revoked from the Marketplace page.
- **No untrusted extension runtime.** Plugins cannot ship arbitrary code that
  NEXUS runs inside the app; that remains not implemented
  (`untrusted_extension_runtime`).

## Manifest format (`plugin.json`)

```json
{
  "id": "my-plugin",
  "name": "My Plugin",
  "version": "1.0.0",
  "author": "you",
  "description": "What it does (max 500 chars).",
  "permissions": [
    { "tool_name": "workspace.read", "permission": "allow" }
  ],
  "mcp": {
    "name": "my-plugin",
    "transport": "stdio",
    "command": "python3",
    "args": ["server.py"]
  }
}
```

- `id`: `^[a-z0-9][a-z0-9-]{1,40}$` — must be unique in the catalog.
- `version`: `MAJOR.MINOR.PATCH`.
- `permissions` (optional, ≤ 10): `tool_name` must be a known tool id or an
  `mcp:`-prefixed tool; `permission` is `allow` or `deny`.
- `mcp` (optional): `stdio` (`command` + `args`, ≤ 400/50 chars) or `http`
  (SSRF-guarded URL). Relative paths that exist next to the manifest are
  resolved to absolute paths at install time.

Layout: either `plugins/<id>/plugin.json` (preferred, keeps files together) or
`plugins/<name>.json`. Invalid manifests are reported under `issues` in the
catalog response and cannot be installed.

## Shipped examples

- `hello-mcp/` — stdio MCP example with one `echo` tool.
- `code-reviewer/` — permission-only example (no executable payload).
