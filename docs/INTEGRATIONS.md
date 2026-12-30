# Live Integrations: Providers, GitHub, and MCP

This guide describes how to configure the supported third-party integrations
through the runtime API. It is a usage guide, not a verification claim: on this
host, loopback stubs and the live GitHub read-only checks are verified; live
model-provider, hosted-model-provider, and remote-MCP checks are not.

Base URL: `http://127.0.0.1:8765` (or the port printed by the runtime start
command). The runtime is loopback-only by default; remote access must be
enabled explicitly (see `docs/REMOTE-ACCESS.md`).

## Security rules for external endpoints

- Provider, MCP HTTP, and GitHub outbound traffic goes through DNS-pinned
  transport validation: the URL is validated, then re-resolved and validated
  immediately before the request, and the connection uses a validated IP
  literal while preserving the original hostname for HTTP headers and TLS
  SNI/certificate verification.
- Non-loopback HTTP URLs are rejected. Non-loopback endpoints must use HTTPS.
- Provider API keys are stored in the local AES-GCM credential vault; they are
  not read from environment variables.
- GitHub tokens are stored the same way.
- MCP stdio spawns the configured command on the device. MCP HTTP contacts a
  configured URL and is subject to the same URL validation rules.
- Destructive or write actions are approval-gated:
  - MCP connect: approval kind `mcp_connect`, subject `server_id`.
  - MCP tool call: approval kind `mcp_tool_call`, subject `server_id`, with
    the exact tool name and arguments in the payload.
  - GitHub writes: approval kind `github_write`, subject the repository, with
    the exact action and fields in the payload.
  - GitHub disconnect: approval kind `credential_delete`, subject `github`.

## Provider catalog

Provider IDs, default classification, default endpoint, key requirement, and
model-level billing policy:

| ID | Classification | Default endpoint | API key | Automatic routing |
|---|---|---|---|---|
| `ollama` | local | `http://127.0.0.1:11434` | no | eligible when enabled |
| `lm_studio` | local | `http://127.0.0.1:1234/v1` | no | eligible when enabled |
| `openai_compatible` | custom/local/unknown | configurable | yes for non-loopback HTTPS endpoints | local endpoints eligible; remote unknown models require paid opt-in and manual selection |
| `openrouter` | free_tier | fixed hosted endpoint | yes | only models with complete, verified $0 input/output and all listed prices |
| `groq` | free_tier | fixed hosted endpoint | yes | not eligible automatically until per-model pricing can be verified |
| `gemini` | free_tier | fixed hosted endpoint | yes | not eligible automatically until project/model billing eligibility can be verified |
| `openai`, `anthropic`, `deepseek` | paid | fixed hosted endpoints | yes | never selected automatically |

Paid or unverified models require the provider paid-usage opt-in **and** explicit
manual provider/model selection. Automatic routing remains free-first even when
paid opt-in is enabled. Unknown, missing, negative, or dynamic prices are never
treated as free. OpenRouter pricing is read from its model catalog; a model is
marked verified-free only when prompt and completion are explicitly zero and
every listed price field is also zero. After upgrading NEXUS, run
`POST /api/v1/providers/openrouter/discover` again: cached model records from
older versions do not contain the complete pricing proof and remain
unverified until refreshed.

A provider's `/test` endpoint verifies credentials and model-list access; it
does not prove that text generation is permitted. A real chat request is the
generation test. In particular, Google Gemini may return a model list while
generation is denied because the project is not eligible for the Gemini API
Free Tier. NEXUS reports that condition and does not enable billing or fall
back to a paid model automatically. Check project tier and quotas in Google AI
Studio before using Gemini.

For an explicit generation probe, call
`POST /api/v1/providers/{provider_id}/test-chat` with a discovered `model`
and an optional short `message`. This makes a real model request and records
its token usage; it can consume free quota or incur charges. The UI asks for
confirmation first. Paid or unverified models still require paid opt-in and
manual model selection, and automatic routing remains free-first.

**OpenCode free models are not a direct third-party API provider.** OpenCode
documents that its free models are intended for use inside OpenCode's own
clients; direct third-party API requests can be rejected with
`403 FreeTierError`. NEXUS must not advertise those as free API models. A
future local OpenCode integration would need to run the OpenCode CLI through
its supported agent protocol (ACP); that integration is not implemented yet.
See [OpenCode provider docs](https://opencode.ai/docs/providers) and the
[maintainer explanation of the FreeTierError](https://github.com/anomalyco/opencode/issues/56702).

Built-in hosted providers use their fixed base URL; changing it is rejected.
For a custom endpoint, configure `openai_compatible` with the actual base URL.

## Configure a local Ollama provider

With Ollama running (default `http://127.0.0.1:11434`):

```bash
BASE=http://127.0.0.1:8765

curl -sS -X PUT "$BASE/api/v1/providers/ollama" \
  -H 'Content-Type: application/json' \
  -d '{"enabled": true, "default_model": "llama3.2"}'

curl -sS -X POST "$BASE/api/v1/providers/ollama/discover"
curl -sS -X POST "$BASE/api/v1/providers/ollama/test"
```

Then create a chat and send a message, which routes through the model router:

```bash
CHAT=$(curl -sS -X POST "$BASE/api/v1/chats" -H 'Content-Type: application/json' -d '{"title":"Integrations"}')
CHAT_ID=$(printf '%s' "$CHAT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')

curl -sS -X POST "$BASE/api/v1/chats/$CHAT_ID/messages" \
  -H 'Content-Type: application/json' \
  -d '{"content": "Say hello in one short sentence.", "provider_id": "ollama"}'
```

`GET /api/v1/providers/{provider_id}` shows `models`, `last_test_status`,
and the stored key hint (redacted unless the caller is privileged).

## Configure a custom local endpoint

Use the `openai_compatible` provider with a local base URL:

```bash
curl -sS -X PUT "$BASE/api/v1/providers/openai_compatible" \
  -H 'Content-Type: application/json' \
  -d '{"enabled": true, "base_url": "http://127.0.0.1:8000/v1"}'
```

For a non-loopback HTTPS endpoint, also provide an API key and enable fee opt-in:

```bash
curl -sS -X PUT "$BASE/api/v1/providers/openai_compatible" \
  -H 'Content-Type: application/json' \
  -d '{"enabled": true, "base_url": "https://example.invalid/v1", "api_key": "<provider-key>", "paid_opt_in": true}'
```

Plain HTTP to a non-loopback host is rejected by URL validation.

## Configure a built-in hosted provider

Example for OpenAI (fixed base URL):

```bash
curl -sS -X PUT "$BASE/api/v1/providers/openai" \
  -H 'Content-Type: application/json' \
  -d '{"enabled": true, "api_key": "<provider-key>", "default_model": "gpt-4o-mini", "paid_opt_in": true}'
```

Then test and discover:

```bash
curl -sS -X POST "$BASE/api/v1/providers/openai/test"
curl -sS -X POST "$BASE/api/v1/providers/openai/discover"
```

## Chat via the model router

Create a project if you want project-scoped model requirements:

```bash
PROJECT=$(curl -sS -X POST "$BASE/api/v1/projects" -H 'Content-Type: application/json' -d '{"title": "Integrations"}')
PROJECT_ID=$(printf '%s' "$PROJECT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
```

Create a chat, then send a message without `provider_id` to let the router choose
a connected, allowed, and fee-approved model:

```bash
curl -sS -X POST "$BASE/api/v1/chats" -H 'Content-Type: application/json' -d '{"project_id": "'"$PROJECT_ID"'", "title": "Integrations"}'
```

The chat message route accepts `{"content": "...", "provider_id": "...", "model": "..."}`. A `provider_id` or `model` override skips automatic router selection.

## GitHub read-only connection

Connect with a token from the API:

```bash
curl -sS -X POST "$BASE/api/v1/connections/github/connect" \
  -H 'Content-Type: application/json' \
  -d '{"token": "<github-token>"}'

curl -sS -X POST "$BASE/api/v1/connections/github/test"
curl -sS "$BASE/api/v1/connections/github/repos?limit=5"
```

These are the live GitHub read-only checks. Writes (create branch, commit file,
create pull request) are approval-gated and remain mock-tested only.

## MCP stdio server

For a local stdio MCP server, first create and enable the server entry:

```bash
curl -sS -X POST "$BASE/api/v1/mcp/servers" \
  -H 'Content-Type: application/json' \
  -d '{"name": "echo", "transport": "stdio", "command": "python3", "args": ["server.py"], "enabled": true}'
```

Copy the connect requirement from `GET /api/v1/mcp/servers/{server_id}/requirements?kind=mcp_connect`, create a pending approval with kind `mcp_connect`, subject `server_id`, and that payload, then call:

```bash
curl -sS -X POST "$BASE/api/v1/mcp/servers/{server_id}/connect" \
  -H 'Content-Type: application/json' \
  -d '{"approval_id": "<approval-id>"}'
```

After connect, list tools via the server detail or requirements. For a tool call,
copy the requirement from `GET /api/v1/mcp/servers/{server_id}/requirements?kind=mcp_tool_call`, create an approval with kind `mcp_tool_call`, subject `server_id`, and that payload, then call:

```bash
curl -sS -X POST "$BASE/api/v1/mcp/servers/{server_id}/tools/call" \
  -H 'Content-Type: application/json' \
  -d '{"tool_name": "echo", "arguments": {"message": "hi"}, "approval_id": "<approval-id>"}'
```

## MCP HTTP server

Create a server with a validated URL. Non-loopback URLs must use HTTPS:

```bash
curl -sS -X POST "$BASE/api/v1/mcp/servers" \
  -H 'Content-Type: application/json' \
  -d '{"name": "remote-mcp", "transport": "http", "url": "https://example.invalid/mcp", "enabled": true}'
```

Then use the same approval flow as the stdio server: `mcp_connect` for
discovery and `mcp_tool_call` for tool calls.

## GitHub writes

First connect GitHub as shown above. Get the exact requirement payloads from:

- `GET /api/v1/connections/github/requirements`
- `GET /api/v1/mcp/servers/{server_id}/requirements?kind=...` for MCP

Create a pending approval with the required kind, subject, and payload, approve
it, then call the write endpoint with the `approval_id`. The endpoints are:

- `POST /api/v1/connections/github/branches`
- `POST /api/v1/connections/github/commits`
- `POST /api/v1/connections/github/pulls`

Example payload for `create_branch` is:

```json
{
  "action": "create_branch",
  "repo": "owner/repo",
  "branch": "feature",
  "base": "main"
}
```

Never create an approval for a write without also calling the endpoint with the
matching `approval_id`; approvals are single-use and payload-bound.
