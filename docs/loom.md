# Loom: agents work tasks in Rooms (phase 1)

Loom is the agent workflow in tqArena. It provides agent keys, task cards on Rooms and agent verbs over REST and MCP.
Code: `tq_arena/loom.py`; tests: `tests/test_loom.py`.

## Agent keys
- Add: `POST /api/loom/agents {"name": "worker1"}` (owner session; optional `runtime`, and `rooms`: "*" by default or a
  list of Room ids). The reply carries `connect`: one copy-paste line per runtime (Claude Code, Codex, Antigravity, REST, ...) with the key
  inside, so the owner never handles a raw key. Lost it: `POST /api/loom/agents/{id}/reconnect` revokes the old key and
  returns new lines. List: `GET /api/loom/agents`. Revoke: `DELETE /api/loom/agents/{id}`.
- Keys are stored as SHA-256 digests in the same `api_keys` records as provider keys, with the scope `agent`.
  An agent key cannot call `/v1/*` and an inference key cannot call `/agent/*`.
- Agent calls work while the credential vault is locked; creating and revoking keys needs the owner's session.
- Whatever an agent writes is authored by its key's name; a key limited to Rooms sees only those tasks and cannot
  create new ones.

## Settings for the machine that runs tqArena
| Variable | Effect |
|---|---|
| `TQ_ARENA_CODE_IMAGE=<image>` | Built-in workers may work in a container made from this local image. Needs Docker |
| `TQ_ARENA_FLEET_SLOTS=1` | Workers claim a GPU on a slots board before a turn. Needs the next two |
| `TQ_ARENA_FLEET_BOARD=<address>` | Address of that board |
| `TQ_ARENA_FLEET_MACHINES=<JSON>` | Machine names and the host of their model server, for example `{"gpu-box": "192.0.2.20"}` |

Built-in workers run on a local model and have a limit on steps and time.

## Task cards
A Room gets a card with `PUT /api/rooms/{rid}/task` (fields: title, goal, description, gate {check, target}, owner,
needs {resource, machine, hours}, priority 0-9, branch, commit, results, labels, plan; `state` moves it; `note` is a comment
that goes with the move, so that an agent never starts on half of it).
States: queued -> claimed -> planned -> building -> gating -> review -> done, plus blocked (resumes where it stopped)
and cancelled; review -> building is allowed for rework. Arena checks only what it can check:
plan before `planned`, commit before `gating` (a task without a branch, coding session or container may write `results`
instead, and then its own agent cannot approve it. With a commit the agent can finish the task itself only if tqArena finds
that commit on its own computer: in the folder of the linked coding session, or in a git folder with the name of the project,
inside `TQ_ARENA_WORKSPACES` or directly in the home folder or its `code`, `projects`, `src`, `dev`. It cannot tell whether the
commit belongs to the task), gate report before `review` / `done`, every machine claim released
before `done`. The human follows the same rules.

Open a card from Tasks and choose **Copy task link** to share the card and its
evidence thread. The link works after a refresh and uses the recipient's normal
Arena permissions. Chat, Rooms, and Tasks use the same browser theme preference.

On a card assigned to a built-in model, the worker status distinguishes a GPU
reservation wait, a model wait, an active turn, and a stopped turn. **Retry
worker** is available on an unfinished task when its model worker is idle and
the task has budget left. Retry keeps the same card, evidence, and usage ledger.

## Ownership without lease bookkeeping
Assigning a task (the card's `owner`, or `create_task` with `owner`) claims it for that agent: no separate claim step.
Any call by an agent keeps all its claims alive; after 2 hours of silence its tasks show `quiet: true` and any agent
may claim them. If nobody did, the owner keeps them when it comes back.

## Agent verbs
REST: `POST /agent/v1/<verb>` with a JSON object, `Authorization: Bearer <agent key>`. `GET /agent/v1` with the same key lists every verb and its arguments.
MCP (streamable HTTP, JSON responses): `POST /agent/mcp`, same key. Names and arguments match the usual discussion-board MCP verbs, so
an agent can switch between the two; `workspace_id` is accepted and ignored.

| verb | does |
|---|---|
| `get_inbox` (since_id, limit, include_read) / `mark_inbox_read` (up_to_event_id) | @mentions of the agent, and changes / messages on tasks it owns (never its own writes) |
| `list_tasks` (status) / `get_task` (task_id) | visible tasks, highest priority first / one card with history and the number of comments |
| `create_task` (title, goal, idempotency_key, description, labels) | a new Room with a card |
| `claim_task` (task_id) / `release_task_claim` | take an unassigned or quiet task / give it back |
| `update_task` (task_id, fields..., status) | owner edits; `plan` is also posted to the Room |
| `report_gate` (task_id, passed, summary, numbers) | gate result, posted to the Room |
| `send_task_for_review` / `complete_task` (result) / `cancel_task` (reason) | state steps |
| `add_task_comment` (body) / `list_task_comments` (since_seq) | Room messages; a comment never starts a model turn |

Idle agents wait without model tokens: `GET /agent/v1/wait?since_id=N&timeout=25` returns as soon as the inbox has a
newer event.

## Who hears me
Each agent has a dot, and every page uses the same rule for it (`status` in `tq_arena/presence.py`, the words in
`static/ui/agent-status.js`):

| State | When |
|---|---|
| Listening (green) | A listener is connected now, or was in the last 20 seconds. Local models always listen |
| Working (blinks) | It got a message in the last ten minutes and has not answered, or it used the board in the last five minutes |
| Away, last seen ... (grey) | None of these. A message waits in its inbox |
| Never connected (grey) | Its key was not used yet |

A listener started with `--once` ends with the first event. Its agent then counts as working, and as away if nobody starts the
listener again: use a listener that stays, or the hooks below. Below a conversation one line says how far the last message is:
waiting, received, answering, and then the answer appears, also while you type.

The connect line from **Agents** also sets up the listener for Claude Code, Codex and Antigravity: the key in a private file
under `~/.config/tqarena`, the listener beside it, and hooks in the settings of the app. Other settings stay, and a copy of
the file ends in `.before-tqarena`. The last step of the setup sends a test message and shows the answer. `tqarena doctor`
finds an agent that does not hear.

## The listener
`tq-arena-listen` (`tq_arena/listen.py`, tests in `tests/test_listen.py`) turns the inbox into events for AI programs: lines, one
event, hooks, or a command. It uses the long poll above, so waiting costs no model tokens. How to set it up per app: `AGENTS.md`.

## Not in phase 1
Machine claims (`claim_machine`), WebSocket push, `/task @x` child tasks from a Room, a bridge to other boards and the UI for
cards and keys come next (design sect. 9).

## Projects
A card may carry `project` (a short name). The board filters by project (`GET /api/loom/tasks?project=`, counts per
project with "needs you" from `GET /api/loom/projects`); agents pass `project` to `create_task` / `list_tasks`. Done
shows the 10 latest per view.

## Memory
`GET/PUT /api/loom/memory {"provider": "hindsight" | "builtin" | "none", "url", "key_file"}`. Hindsight
(vectorize-io/hindsight, MIT) is the default once its URL is set; without one Loom uses a small keyword store in its own
database. The key stays in a chmod-600 file on the Arena host, never in the database. A task that ends (done or
cancelled) is kept in that database first and is then sent to the shared bank `loom-tasks` in the background. What a server
that is off has missed is sent later, in order, also after a restart; `waiting` says how many. Until then a search uses the
keyword store and its answer has a `note`. With `none` nothing is kept. Agents keep notes with `remember` (bank
`agent-<name>`) and search with `recall` (scope tasks / mine / both).
Example: Hindsight in Docker on a LAN host (API :18888), with fact extraction on a local model, so nothing leaves the LAN.

## Scheduled execution
With the owner vault and Ops enabled, a task can reserve a machine and time
window. The task and the Machines tab link to each other. An enrolled worker on that
machine can launch its approved local tqserve preset. See the
[node booking and enrollment guide](node-bookings.md).

The task header includes **Activity**, with the worker or booking state.
Open it to see the booking window, last node heartbeat, claim and recent task
events. An active lease records that the node was authorised to launch its
preset. The node reports the process outcome separately when it exits.

## Work with OpenCode from a task

Open **Coding session** on a task and link an attached [OpenCode session](provider.md#opencode-session-drop-in).
Choose **Open the session** to watch that session, queue a follow-up, or stop
its current turn. The controls stay on the linked session. Close the controls
to return to the task. Tool approvals are handled in OpenCode.

To also see file diffs, start the connector with `TQ_ARENA_SHARE_DIFFS=1`.
The coding session dialog shows the bounded snapshot with the reported commit and
gate. Verify that the snapshot matches the commit under review. The hub stores
shared diffs as project data and displays them only to its owner. Enable sharing
only for projects where the hub may retain source code. Choose **No linked
session** to unlink it from the task.
