# tqArena architecture

tqArena is the browser companion to tqLLM: one local web app to compare engines, run discussions between models and
agents, work with documents and knowledge, and hand tasks to agents. It connects to engines that are already running
(tqLLM `tqserve`, llama.cpp, vLLM, cloud APIs); it never starts a model. The Python package is `tq_arena`, the command
is `tqarena`.

Status words in this file: **built** = on `main` with tests; **opt-in** = built, off until configured; **planned** =
designed or in progress on a branch, not on `main`.

## Product areas

| Area | What it does | Status | Code | Docs |
|---|---|---|---|---|
| Compare | One prompt to N windows (engine, model, params each); live TTFT, prefill/decode tok/s with provenance; branches, regenerate/fork, HTML/SVG preview, attachments, history | built | `server.py`, `store.py`, `static/index.html` | `docs/chat-and-compare.md`, `demo/01-compare` |
| Rooms | Shared discussion: named participants on model profiles, chair, `@name`, `/synthesize`, `/stop`, `/rules`, follow-up budget, per-engine admission, attachments and links, member error actions | built | `agora.py`, `room_store.py`, `moderator.py`, `admission.py` | `docs/rooms.md`, `demo/02-room` |
| Agents in chats and Rooms | Read-only agent tools offered to models (`agent_tools.py`); the fleet router names the answering model (`router` SSE event) | built | `agent_tools.py`, `server.py` | `docs/coding-agents-in-rooms.md` |
| Session history | Sessions that coding agents left for the chat's folder: list, search, read, restore as a chat or in the agent itself; nothing is written to their files | built (owner only) | `agent_sessions.py`, `static/ui/old-sessions.js` | `docs/tools-and-profiles.md` |
| Changes | What is different in the chat's folder; undo with put back, commit, pull request | built (owner only) | `changes.py`, `static/ui/changes.js`, `static/ui/project-folder.js` | `docs/tools-and-profiles.md` |
| Own copy for a chat | Its own files and branch, so chats can work at the same time | built (owner only) | `chat_copy.py`, `static/ui/chat-copy.js` | `docs/tools-and-profiles.md` |
| Tasks and agents (Loom) | Agent keys, task cards on Rooms, agent verbs over REST and MCP; built-in worker turns on local models (bounded, budgets kept across turns), task workspaces in a container | built; container workspace and fleet slots opt-in | `loom.py`, `loom_runner.py`, `task_workspace.py`, `worker_slots.py`, `static/loom.html` | `docs/loom.md` |
| Project memory | Opt-in conversation memory per project, explicit project decisions shared with chats and IDE agents, import of decisions from local Moraine | opt-in | `workspace.py`, `memory_providers.py`, `moraine_import.py` | `docs/workspace.md` |
| Documents | Upload into a chat, local-only embeddings search, categories, cited passages | built (owner only) | `documents.py`, `document_store.py` | `docs/workspace.md`, AGENTS.md "Documents" |
| Knowledge and workspace | Collections + retrieval (keyword, optional embeddings), memory, folders/tags/pins, prompt templates | built | `workspace.py` | `docs/workspace.md` |
| Notebooks | Jupyter-like notebooks: Python and markdown cells, one local IPython kernel per notebook, inline DataFrame / matplotlib output, `image()` pictures on the local image engine and PDF reports (`pdf()`, Export PDF), a chat per cell that asks a local engine for code (diff, accept, run), explain / fix error, .ipynb import/export | built (owner only; host execution) | `notebook.py`, `notebook_store.py`, `notebook_helpers.py`, `notebook_pdf.py`, `plain_words.py`, `static/notebook.html` | `docs/notebook.md` |
| Scheduled prompts, isolated Python | Recurring prompts (5 min to 7 days, one at a time, vault required); sandboxed Python runs | opt-in | `workspace_extras.py` | `docs/workspace.md` |
| Accounts | Owner vault and login, member/viewer accounts with private stores and engine/tool grants, TOTP MFA, `--no-login` for a trusted single-owner box | built | `auth.py`, `vault.py`, `team.py`, `mfa.py`, `access.py`, `local_owner.py` | `docs/production.md`, `docs/team-access-design.md` |
| Provider for coding clients | Arena Auto/Team as an authenticated OpenAI-compatible provider (`/v1/*`) with a shared moderator; client sessions (watch, follow-up, Stop) | built | `provider.py`, `moderator.py`, `connectors.py`, `provider_bridge.py` | `docs/provider.md` |
| Setup assistant | Explains settings and prepares reviewable engine/profile/MCP changes | built | `setup_assistant.py` | `docs/ai-setup.md` |
| Tools | `web_search` (DuckDuckGo, SearXNG, Tavily) and MCP servers (stdio, streamable HTTP) | built | `tools.py` | `docs/tools-and-profiles.md` (page: Add-ins), `demo/04-mcp` |
| Ops: machines, slots, work queue | Machine slots (gpu / cpu per machine, FIFO queue, watcher samples) and a work queue, API-compatible with an existing slots board so the `slot` and `task` CLIs work unchanged; dispatcher on the Arena store (fillers in dry run), read-only history copy, drift check; Loom `claim_machine` / `release_machine` | opt-in (`TQ_ARENA_OPS=1`) | `ops.py`, `ops_store.py`, `ops_import.py`, `ops_dispatch.py`, `ops_history.py`, `ops_drift.py` | `docs/ops-slots.md` |

## Process and modules

One process: FastAPI + uvicorn (`tq_arena/server.py:main`). `server.py` owns config, engines, `/api/chat` (SSE and
WebSocket), the tool-call loop, metrics and sessions. Each feature is a module with an `install(server)` function that
builds an `APIRouter` and includes it; the install order is at the end of `server.py`. A feature keeps its routes in its
module and its tables in a store mixin.

| Module | Routes |
|---|---|
| `server.py` | `/api/config`, `/api/engines*`, `/api/chat`, `/api/chat/ws`, `/api/sessions*`, `/api/runs*`, `/api/profiles*`, `/api/tools*`, `/api/attachments*`, `/api/health`, `/mock/v1/*` (test mode) |
| `agora.py` | `/api/rooms*`, `/api/admission` |
| `loom.py` | `/api/loom/*`, `/api/rooms/{rid}/task`, `/agent/v1/*`, `/agent/mcp` |
| `documents.py` | `/api/documents*` |
| `workspace.py` | `/api/workspace*`, `/api/knowledge*` |
| `notebook.py` | `/notebook`, `/api/notebooks*` |
| `workspace_extras.py` | `/api/schedules*`, `/api/code/executions*`, `/api/media/capabilities` |
| `provider.py` | `/v1/models`, `/v1/chat/completions`, `/api/provider*`, `/api/moderator*` |
| `connectors.py` | `/api/client-sessions*`, `/api/connectors/ws` |
| `setup_assistant.py` | `/api/setup*` |
| `ops.py` (only with `TQ_ARENA_OPS=1`) | `/api/slots`, `/api/schedule`, `/api/claim`, `/api/wait`, `/api/release`, `/api/task/*`, `/api/tasks*`, `/ops/slots`, ... (see `docs/ops-slots.md`) |
| `auth.py`, `mfa.py`, `team.py` | `/api/auth/*`, `/api/team/users*` |

UI: one HTML file per page, shared files in `static/ui/`, no build step (`docs/design.md`). `static/index.html` (chat, compare,
Rooms, settings, documents, workspace; vanilla JS, vendored marked / DOMPurify / highlight.js) shows the others in its frame: `static/loom.html` (tasks and agents board), `static/notebook.html` (notebooks), `static/benchmarks.html`.

## Storage

- `data/config.json`: settings; encrypted by the vault once one is initialised (`vault.py`).
- `data/arena.duckdb`: one writer per data directory. `DuckDBStore` (`store.py`) implements the `ConversationStore`
  protocol and mixes in `RoomStore` (`room_store.py`), `ControlStore` (`control_store.py`: provider, agent-key and
  client-session records), `DocumentStore` (`document_store.py`), `NotebookStore` (`notebook_store.py`: `notebooks`, `notebook_cells`) and `OpsStore` (`ops_store.py`, `ops_*` tables). Feature code reaches the database only through
  these methods.
- `data/documents/`, attachment and workspace files under the data directory (`TQ_ARENA_DATA_DIR`), never under
  `static/`. Team members get private stores.
- Browser-only state (drafts, layout, mode) lives in `localStorage`.

## Security model

- Single owner by default. Development mode binds 127.0.0.1 and has no login; `--production` requires an initialised
  vault (`--init-vault`), an owner login, 8-hour sessions and a CSRF header on every write; cross-origin writes and
  sockets are refused. `--no-login` opens a vault-protected Arena without sign-in on a trusted machine (unlock file
  `~/.config/tq-arena/unlock`, mode 600).
- Without a sign-in (no vault, or the owner session that `--no-login` adds), routes that change the settings, hand out
  keys, or read and run things on this computer answer only when the client and the `Host` header are loopback. Chats,
  Rooms and the task board stay open to whoever reaches the port. An owner who signs in is served from everywhere.
  The guard is `local_owner.host_routes(server)`; `tests/test_public_security.py` fails for a new writing route that has
  neither the guard nor an entry in its list.
- Secrets (engine keys, MCP headers/env) are encrypted in the vault, masked on reload and never put in profiles.
- Accounts (`team.py`): owner-managed member and viewer roles, explicit engine and tool grants, private data; resource
  checks fail closed (`access.py`). MFA is TOTP with one-use recovery codes.
- Keys: inference keys (`/v1/*`) and agent keys (`/agent/*`) are stored as SHA-256 digests with separate scopes; agent
  calls work while the vault is locked, creating or revoking keys needs the owner session.
- Documents are sent only to local engines (loopback, RFC1918, `localhost`, `.local`, `.test`); cloud kinds are refused.
- Tool and document text is treated as data, not instructions. Agent tools are read-only and limited to the caller's
  visible turns. The setup assistant only proposes; a human applies.
- Execution: client-side coding tools run in the client, never on Arena; isolated Python and Loom task workspaces run in
  a sandbox or container (`TQ_ARENA_CODE_IMAGE`); fleet GPU claims are off unless `TQ_ARENA_FLEET_SLOTS=1`
  (with `TQ_ARENA_FLEET_BOARD` and `TQ_ARENA_FLEET_MACHINES`; no machine list is built in).
- Notebooks execute code on the host, as the Arena user, with no sandbox (unlike isolated Python above). Every
  `/api/notebooks*` route is owner only: owner session + CSRF with a vault; team accounts get 403; inference and agent
  keys never reach them; without a vault (development) only a loopback client with a loopback `Host` header is served,
  so `--allow-unauthenticated` LAN instances cannot execute and DNS rebinding is refused. With `--no-login` the
  synthesized owner gets the same loopback rule (`TQ_ARENA_NOTEBOOK_REMOTE=1` lifts it). Notebook context goes to local engines only; kernel HTML is sanitised.
  Details: `docs/notebook.md`.
- Ops routes exist only with `TQ_ARENA_OPS=1` and need the login unless `TQ_ARENA_OPS_OPEN=1`, which gives them the
  slots board's LAN trust model (the CLIs carry no Arena login); the rest of Arena still needs the login.
- Link fetches are bounded and public-web only (`link_fetch.py`).

## Run, test, deploy

```sh
uv sync && uv run tqarena --port 7860                       # development, http://127.0.0.1:7860
uv sync --locked --group test
uv run --no-sync python -m pytest -m 'not e2e and not live' -q          # backend
uv run --no-sync python -m pytest -m 'e2e and not live' -q              # Chromium, full browser suite
ARENA_BROWSER=firefox uv run --no-sync python -m pytest -m 'e2e and critical and not live' -q
ARENA_BROWSER=webkit  uv run --no-sync python -m pytest -m 'e2e and critical and not live' -q
```

Tests start disposable Arena servers on free ports with fixture engines and MCP servers; they never touch a GPU or a
real data directory. Production (native or Docker, HTTPS proxy, backups, rollback): `docs/production.md`. CI:
`.github/workflows/tests.yml` (backend, three browsers, Docker smoke).
