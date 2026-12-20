# 7. Expose the AP tools over MCP, read and propose only

Status: accepted, 2026-12-20

## Decision

`p2p-mcp` (stdio or streamable HTTP) exposes `list_open_exceptions`, the eight read tools and
`propose_resolution`, with MCP tool annotations (`readOnlyHint` on reads). A proposal from an MCP client
passes through the same policy guard, is stored as an agent run with mode `mcp`, and is audited as
`mcp:<client-name>`. The server refuses to start if `ERP_WRITE_TOKEN` is set in its environment.

## Consequences

Any MCP client (Claude Desktop, Claude Code, an internal agent) can investigate exceptions and leave a
recommendation, but a person still decides in the app. Proposals are only accepted for invoices in the
exception state.
