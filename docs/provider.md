# Arena as your coding provider

Open **Add-ins > Coding tools**. Set up and unlock the password vault, tick the profiles coding tools may use, choose who writes the final answer, and tick **Coding tools may use my models**. **Make a key** and copy the Pi or OpenCode settings shown there. Keys are shown once; Arena keeps SHA-256 digests, and supports immediate revocation. Engine credentials stay in the existing encrypted vault or external credential references.

- `arena-auto`: one selected expert answers.
- `arena-team`: one draft, one independent review, then an expert writes the final answer. Only the final answer enters the coding client's assistant stream. Review is advisory; nobody claims to have run a tool during review.
- One global moderator selects among eligible participants. Local rules are the default. An explicitly selected OpenAI-compatible profile can act as moderator; it is excluded from provider writers. Hosted Jev is opt-in using an environment credential reference. Model decisions cannot override eligibility, budgets, permissions or tool-continuation affinity. Invalid or slow decisions fall back to rules.

For opt-in adaptive review, send `"arena_review": "adaptive"` with
`"model": "arena-auto"`. When two eligible profiles exist, prompts of 800+
characters, fenced code and review cues trigger draft, peer critique and
final response. Short routine requests keep one expert. The trace records
the decision and planned calls. Tool continuations stay with the original
writer. Omit the field for the usual Auto behavior.

Provider endpoints use scoped bearer keys rather than browser cookies:

```text
GET  /v1/models
POST /v1/chat/completions
Authorization: Bearer <your Arena inference key>
```

Supports text messages, developer/system instructions, streaming and nonstreaming completions, usage when available, temperature/top_p/top_k/seed, stop, reasoning controls when the executor advertises support, function tools, forced tool choice and parallel calls. Unsupported request controls and image input are rejected explicitly. Maximum eight concurrent requests, three-minute orchestration deadline, two-second moderator deadline and bounded output. Context policy is a conservative UTF-8 request-content budget; exported token-window estimates are a quarter of that budget. It is not an upstream tokenizer count.

Before exporting a coding executor, use **Check tools**. This makes a harmless forced function-call request and executes nothing. The successful probe is tied to the saved profile/engine configuration; editing it requires re-verification. Claude/Codex login bridges that cannot return function calls can still review text, but cannot execute coding turns.

Arena passes the client's tool declarations to the writer and returns validated calls with opaque stable IDs. **The caller executes them and retains its approval policy.** Arena never calls its own MCP tools for a coding-client request. Tool replies stay pinned to the original executor for 24 hours and fail explicitly if its configuration changed. Completed requests can be replayed with `Idempotency-Key`; running/interrupted requests are never silently repeated. Revocation, client disconnect, Stop and server shutdown cancel work. After a restart, unlock the vault before reconnecting clients.

The owner-authenticated request trace records routing, draft/review content, timing, writer and usage. It does not include model reasoning. If an internal call has no usage, the combined completion omits usage rather than underreporting it. History and review text are private local conversation data: protect the Arena data directory.

## OpenCode session drop-in

The provider alone cannot discover sessions inside a client process. Install the outbound plugin once for projects you want to attach:

1. Copy `plugins/opencode/tq-arena.ts` to your project's `.opencode/plugins/` directory, or add its absolute path to OpenCode's `plugin` configuration.
2. Set `TQ_ARENA_URL` and `TQ_ARENA_CONNECTOR_KEY` in that OpenCode process's environment. Create a key with the connector scope. For correlation with provider requests, use the same key with both inference and connector scopes; separate keys work for attachment but intentionally cannot cross-correlate ownership.
3. Configure provider id `tq-arena` using the exported JSON and `TQ_ARENA_API_KEY`. Reload OpenCode once to load the plugin.
4. Open **Coding sessions** in the sidebar, or on the page **Add-ins > Coding tools**. Pick a session to watch, send a follow-up, or stop it. Closing the panel leaves the session running.

In a task, open **Coding session**, select that task's OpenCode session, and choose
**Open the session**. The session selection stays pinned to the task. Review the
worker's reported commit and gate there. For the **Changes** view, set
`TQ_ARENA_SHARE_DIFFS=1` in the OpenCode process and reload the plugin. Enable
sharing only for projects where you intend to send code diffs to Arena.

Use HTTPS or an SSH tunnel: the plugin refuses plaintext remote connections. The first WebSocket frame authenticates; keys never enter URLs. The plugin attaches only sessions in its own project and uses OpenCode's SDK for snapshots, promptAsync and abort. There is no arbitrary command execution, approval bypass, transcript directory scan or local HTTP proxy.

Snapshots are bounded to 12 recent project sessions and 80 messages/session, refreshed on events and at a three-second interval. Watching makes no model calls. Busy follow-ups queue until idle. Only one outstanding Send is allowed. After uncertain delivery, inspect OpenCode before retrying: Arena never resends automatically. Reconnect uses stable instance/native session IDs. Restart/disconnect marks sessions offline and pending commands cancelled/unconfirmed.

Provider API key holders can infer only; connector holders can attach only. Owner browser authentication and CSRF protect controls and traces. Anyone with a connector key can publish sessions under that key's identity; use separate keys per trusted client.

## Validation

```sh
uv run --no-sync python -m pytest tests/test_arena_provider.py -q
uv run --no-sync python scripts/provider-client-smoke.py
```

The second command requires installed Pi/OpenCode and runs them against disposable Arena and a real HTTP fixture, with isolated client directories. It does not call hosted models or prove credentialed live-engine tool support. Hosted Jev and local model moderation quality require separate live gates before adoption.


The optional moderator promotion runner is `scripts/moderator-gate.py`. Supply at
least 500 independently labelled JSONL holdout cases with `id`, `state`,
`candidate_ids`, `action`, and `acceptable_participant_ids`; authenticate through
`TQ_ARENA_GATE_USER` and `TQ_ARENA_GATE_PASSWORD`. It records input SHA-256,
per-case decisions, accuracy, fallback rate and p95 latency. Default gates are
95% accuracy, <=2% fallback and <=1 second p95; criteria and results are explicit.
It never promotes or changes the moderator automatically. Transport fixtures are
not substitutes for those held-out labels.
