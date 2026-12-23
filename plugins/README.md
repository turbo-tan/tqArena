# Extending Arena

Arena already has three opt-in extension boundaries. Reuse them instead of
adding a second tool executor or calling providers directly from the browser.
See [CONTRIBUTING.md](../CONTRIBUTING.md) for tests and security expectations.

## Add tools with MCP

A tool plugin is an MCP server: stdio for a local process, or streamable HTTP
for a service. Configure it in **Tools -> Add MCP server**, then save/connect.
Arena discovers its schemas and exposes names as `<server id>__<tool name>`.
Enable the discovered server in the composer or save it in a participant profile.
Server IDs must not contain `__`. The same tool lifecycle is used by chat and rooms.

The included [text-tools example](mcp/text_tools.py) exposes `word_count`, takes
only supplied text, and performs no file/network access. In a checkout:

```json
{
  "id": "text",
  "transport": "stdio",
  "command": "/absolute/path/to/tq_arena/.venv/bin/python",
  "args": ["/absolute/path/to/tq_arena/plugins/mcp/text_tools.py"],
  "enabled": true
}
```

Use your actual interpreter/script paths in settings. No extra package is needed
beyond Arena's locked dependencies. A model sees `text__word_count`; input
`{"text":"hello Arena"}` returns `2`. Keep stdio stdout reserved for the MCP
protocol; send diagnostics to stderr. Validate inputs, bound output and return
errors explicitly. Disabling or changing configuration must close the previous
connection/process. Add a transport test like `tests/test_plugin_example.py`.

MCP plugins are trusted local programs, not sandboxed browser code. Configure
only commands/services you trust. Store secret environment values/HTTP headers
through Arena's encrypted settings; do not put real values in shared examples.

## Add model providers

For an OpenAI-compatible server, add an engine with a `/v1` base URL and model ID.
Declare supported capabilities instead of guessing vision, tools or thinking.
Other protocols belong in a server-side adapter that preserves `_stream_once`'s
normalized events, or in a loopback protocol bridge. The
[existing provider bridge](../docs/production.md) is the reference for serialized
CLI providers, credential references, cancellation, bounded output and deadlines.
Do not present buffered CLI output as measured token streaming.

## Attach a coding client

[OpenCode reference plugin](opencode/tq-arena.ts) implements the outbound client
attachment path. [Provider/connector documentation](../docs/provider.md) describes
registration, session identity, command ACKs and uncertain-delivery handling.
The client owns tool execution and approvals. Connecting must not replay prompts
or create duplicate paid requests. Never auto-retry a command whose delivery is
unconfirmed.
