# Contributing to tqArena

tqArena is a Python application whose pages are plain HTML, CSS and JavaScript in `static/`, with no build
step. The shared parts, the words and the rules of the design are in [docs/design.md](docs/design.md). Start with [AGENTS.md](AGENTS.md) for the source map and event contract,
[architecture](docs/architecture.md) for the module and route map,
[production setup](docs/production.md) for authentication/deployment, and
[feature review](docs/feature-review.md) for measured verification and limits.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and Python 3.12 - 3.14.

```sh
uv sync
uv run tq-arena --port 7860      # open http://127.0.0.1:7860
```

Development mode has no login: bind it to loopback only. Stop it with
`fuser -k 7860/tcp` (not `pkill -f tq-arena`, which also matches your own shell).
Settings and history go to `data/` (gitignored); set `TQ_ARENA_DATA_DIR` to keep
a separate data directory per checkout.

## Running against your own tqLLM engine

Arena talks to any OpenAI-compatible server. To use a local tqLLM `tqserve`:

1. Start tqserve with a model (see the tqLLM README), e.g. listening on `127.0.0.1:8086`.
2. In Arena paste `localhost:8086` into the first-run form and press **Connect**
   (Arena adds `/v1`, lists the models and saves the engine).
   Or add it under **Settings > Connections > Connect a model**.
3. A tqserve on another machine: tunnel it, `ssh -N -L 8086:127.0.0.1:8086 <host>`,
   and connect to `localhost:8086`. Do not expose tqserve or dev-mode Arena on a network.

What Arena uses from the engine: `POST /v1/chat/completions` with `stream: true`
(text, `reasoning_content`, `tool_calls`, final `usage` + `timings`), `GET /v1/models`,
optional `GET /admin/slots` (parallel capacity) and `/v1/embeddings` (documents).
The full contract is in AGENTS.md, "Engine contract". Without an engine, tests
use the built-in fixture engine (`TQ_ARENA_TEST_MODE=1`); fixture rates are not
measurements.

## Code layout (where to start)

| Path | What |
| --- | --- |
| `tq_arena/server.py` | FastAPI app, `/api/chat` SSE proxy, tool-call loop, metrics |
| `tq_arena/agora.py`, `room_store.py`, `moderator.py`, `admission.py` | Rooms: routes, storage, moderator, per-engine admission |
| `tq_arena/store.py` | `ConversationStore` / `DuckDBStore` (history in `data/arena.duckdb`) |
| `tq_arena/documents.py`, `workspace.py` | Documents, knowledge, memory |
| `tq_arena/loom.py` | Tasks and agents (agent keys, REST/MCP) |
| `static/index.html` | The app page: chat, Rooms, settings (vanilla JS, vendored libraries in `static/vendor/`) |
| `static/ui/` | Look and building blocks shared by every page: theme, buttons, menus, dialogs, icons, sidebar; see `docs/design.md` |
| `tests/` | pytest; `*_e2e.py` drive a real browser with Playwright |

Optional features that need extra services (Ops slots, fleet workers, Hindsight
memory, Moraine import, the improvement-job runner) are off by default; their
tests use local fixtures and the rest skip when the service is missing.

## Branches, pull requests and review

Same model as turbo-tan/tqllm:

- `main` is the only integration branch. There are no long-lived develop branches.
- One branch and one pull request per issue, branched from current `main`, named
  `<github-handle>/<topic>` (e.g. `jdoe/room-export`). Keep PRs small; rebase
  on `main` when it moves.
- Every change comes with tests: a bug fix adds a test that fails on the old code;
  a feature adds tests for its routes and, for UI, an e2e case.
- A PR needs the maintainer's approval and green CI (or, while hosted CI is
  unavailable, the test commands below pasted with their results). Merges are
  squash merges by the maintainer.
- Commit messages: imperative summary line, a body that says why. ASCII only.
- Never commit secrets, API keys, `.env` files, `data/`, logs, screenshots of a
  real instance, private host names, IP addresses or home-directory paths. Use
  `127.0.0.1`, `localhost`, `example.test` or RFC 5737 addresses in examples and tests.

## Set up and test

Install Node.js for the JavaScript syntax/helper tests. Node is not required to
run Arena, and the UI has no build step.

```sh
uv sync --locked --group test
uv run --no-sync python -m playwright install --with-deps chromium firefox webkit
uv run --no-sync python -m pytest -m 'not e2e and not live' -q
uv run --no-sync python -m pytest -m 'e2e and not live' -q
ARENA_BROWSER=firefox uv run --no-sync python -m pytest -m 'e2e and critical and not live' -q
ARENA_BROWSER=webkit uv run --no-sync python -m pytest -m 'e2e and critical and not live' -q
```

Tests start actual HTTP/WebSocket/MCP services using disposable data directories.
Do not point tests at `data/arena.duckdb`, a user's live instance or real credentials.
The browser fixtures route only CDN assets to pinned, licensed local files; do
not browser-mock application endpoints. Mark cross-browser acceptance paths
`e2e` and `critical`. Failure screenshots and traces go in `test-results/`.
Fixtures do not demonstrate model quality, throughput or credentialed access. The scripted models
(`script:alpha`, `script:tag-beta`, `script:echo`, `script:commands`, `script:slow`) run only with `TQ_ARENA_TEST_MODE=1`.
A real-engine check requires explicitly configured `ARENA_LIVE_URL` and
`ARENA_LIVE_ENGINE_ID` pointing at an engine you run yourself.

## Extension paths

Use [the plugin guide](plugins/README.md) and choose the smallest existing path:

| Extension | Existing interface | Main tests |
| --- | --- | --- |
| Model provider | OpenAI-compatible engine config or a protocol bridge | `test_backend.py`, `test_provider_bridge.py` |
| Tools | MCP stdio or streamable HTTP, discovered by `MCPPool` | `test_tools.py`, `test_mcp_lifecycle.py` |
| Attach a coding client | Outbound connector protocol; OpenCode reference plugin | `test_arena_provider.py`, `test_arena_provider_e2e.py` |
| Conversation storage | `ConversationStore` methods | `test_store.py`, `test_production_rooms.py` |
| UI | `static/index.html`, `static/ui/` and the existing event protocol; `docs/design.md` | `test_shell_e2e.py`, `test_ui_theme.py`, `test_usability_e2e.py`, `test_workflows_e2e.py` |

Keep provider-specific logic out of UI rendering. Normalize text, reasoning,
tool calls, errors and completion through the existing event protocol. Preserve
per-field metric provenance: a streamed text event is not a token. Access storage
through `ConversationStore`; any schema change must migrate old data and have
restart tests. Keep extensions opt-in and keep configuration validation explicit.

## UI acceptance

- Review chat, rooms, settings, history and artifact previews in dark/light themes,
  at 320/390/768 px and desktop.
- Align related actions. Use labelled icons for common actions; retain text for
  primary saves and unfamiliar/plugin actions. Do not substitute a generic icon
  for an unknown operation. Touch controls need 44-pixel targets on mobile.
- Provide accessible names, visible keyboard focus, Escape dismissal and focus
  restoration. Modal settings contain Tab focus; side-by-side artifact previews
  remain non-modal so the composer stays usable.
- Preserve drafts during IME composition. Ctrl/Cmd+Enter must not send text still
  being composed. Check empty input, Stop, interrupted/error responses and retry.
- Respect scrolling away from a streaming response. Preserve compact/collapsed
  room preferences and distinct agent labels alongside colours.
- Render model Markdown through the existing sanitizer. Run generated HTML only
  inside the existing sandbox; never grant `allow-same-origin` with scripts.
- Reuse CSS variables and the icon helper. No extra CDN libraries or build system
  without a discussed need. Honour reduced motion and check iOS input font sizes.

## Security and review

Keep credentials in the encrypted vault or supported secret references. Never
commit tokens, credentials, production history, private paths or live config.
MCP processes execute locally; document their capabilities and require explicit
configuration. Do not silently invoke tools or start paid model calls from UI
navigation. Client-side tools/commands must retain the client's approval boundary.

Before proposing a change, run the relevant backend tests, the full Chromium
suite and critical Firefox/WebKit workflows. Add a failing regression for a bug,
update `docs/feature-review.md` with actual counts and honest remaining gates,
and include before/after screenshots for UI changes. Explain the problem, the
resulting behaviour, test commands and limits. A local check is not a release;
releases and tags are made by the maintainer.
