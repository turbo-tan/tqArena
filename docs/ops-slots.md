# tqArena Ops: machine slots and work queue (phase 1)

Arena provides an optional machine-slots board and work queue. Its API is compatible with
an existing slots board (`slots.py`). Set `SLOT_BOARD` in compatible `slot` and `task` clients
to the Arena address for your deployment.

- Code: `tq_arena/ops.py` (routes), `tq_arena/ops_store.py` (`OpsStore` mixin of `DuckDBStore`, `ops_*` tables in
  `arena.duckdb`), `tq_arena/ops_import.py` (importer).
- Tests: `tests/test_ops.py` holds the semantics, ported from that board's own tests. `tests/test_ops_compat.py`
  runs the real `~/bin/slot` and `~/bin/task` against Arena and against a local copy of `slots.py`, and requires the
  same output and exit codes. It also tests import and the vault gating.

## Switches

| Variable | Effect |
|---|---|
| `TQ_ARENA_OPS=1` | Installs the ops routes. Without it, none of them exist. |
| `TQ_ARENA_OPS_SEED=<file>` | Machine list for a fresh board (see Machines). Default: `<data dir>/ops-machines.json` when it exists. |
| `TQ_ARENA_OPS_OPEN=1` | Exempts the ops routes from the credential vault login. The CLIs carry no Arena login, so a vault-protected Arena needs this flag. With it, the ops routes have the same trust model as the slots board: anyone on the LAN can read and write them. The rest of Arena still needs the login. |

## Machines

A fresh install has no machines; the page (**Tasks > Machines**) says so and has **Add a machine**
(`POST /api/machines {"name", "desc", "kind"}`, a normal Arena write that needs the login; not a slots.py route).
A deployment can preset its list with a seed file, read once on the first start while the list is empty and never
applied again, so later edits stay:

```json
{"machines": [{"name": "gpu-worker", "desc": "3090 box", "kind": "3090"}], "host_names": ["myhost"]}
```

`kind` is optional (guessed from the description: 3090, gb10, 5060ti, mac, else cpu). `host_names` are names that
cannot be a holder (besides `root` and the machine names), so `SLOT_HOLDER=myhost` is refused like on slots.py. Keep a
deployment's machine list outside the repository. You can generate a seed
from another board's schedule using `tq_arena.ops_import.seed_from_schedule`.

## Endpoints

These match slots.py. Bodies are `json.dumps` with default separators, and errors are `{"error": ...}` with the same
status codes: 400 for bad input, 403, 404, and 409 for taken, gpu busy or queued.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/slots` | Live claims |
| GET | `/api/schedule[?hours=N]` | Every machine x resource with its holder, queue and watcher sample. History is the last 30 ended claims, or every claim ended in the last N hours (2,000 at most). |
| GET | `/api/claim?id=N` | `slot check`: `live` plus the release note |
| POST | `/api/claim` | `{machine, resource, holder, task, hours, adopt}` |
| POST | `/api/wait` | Join the FIFO queue (`priority` 0 means owner-asked and goes first). An empty queue on a free slot claims at once. |
| GET | `/api/wait?id=N&timeout=S` | Long-poll, at most 900 s, that returns when the wait is granted or cancelled |
| POST | `/api/release`, `/api/renew`, `/api/cancel`, `/api/bump` | As in slots.py |
| POST | `/api/observe` | Watcher sample. Accepted from 127.0.0.1 only. Idle release after 60 min. |
| GET | `/api/usage[?hours=24]` | GPU use per machine, from the watcher samples |
| POST | `/api/task/{add,next,done,block,requeue,heartbeat}` | The work queue |
| GET | `/api/tasks`, `/api/tasks.md` | Open and latest done items. The `.md` path returns the lanes board as `text/plain`. |
| GET | `/api/inbox?agent=X[&read=1]`, `/api/status` | Dispatcher notices and the dispatcher's hourly status block |
| GET | `/ops/slots` | The HTML board. slots.py serves it at `/`, which Arena already owns. |

A 15 s background task hands slots freed by expiry to the head of their queue, as slots.py's `tick` does.

## Import an existing board

- `tq_arena.ops_import` reads the machine list and current snapshot through
  the source board's GET API. It only sees history returned by the API.
- `tq_arena.ops_history` reads a local SQLite copy through a read-only
  connection and preserves IDs and history. Back up the destination before
  replacing its Ops records.
- `tq_arena.ops_drift` compares two boards with read-only requests. Keep
  one board authoritative for writes during a migration.
- `tq_arena.ops_dispatch` can run fillers over SSH from an operator-provided
  machine list. Set `TQ_ARENA_OPS_FILLERS_DRY_RUN=1` on a staging instance.

## Loom tasks and machine claims

Loom task cards (`tq_arena/loom.py`) already have `needs {resource, machine, hours}` and a `claims` list. The rule
"every machine claim released before done" was waiting for the `claim_machine` verb in design sect. 4.4. With Ops on:
- `claim_machine` (task_id, machine / resource / hours, defaulting to the card's needs) takes a slot on this board as
  the agent and records it on the card.
- `release_machine` (task_id, claim_id, note) releases the slot; the note is required.
- `complete_task` first marks card claims that the board no longer holds as released. That covers the `slot` CLI, the
  watcher and expiry.

The work-queue items (`task` CLI, `q<N>` ids, states queued / running / blocked / done) stay in `ops_tasks`. They are
the CLI contract, and they are lightweight queue entries without a Room. A Loom card is a Room with a nine-state
template. Converting a `q` item into a Loom card (or the reverse) is a later phase.

## Switching SLOT_BOARD

Point clients at the Arena service using their `SLOT_BOARD` environment
variable. Start against a staging board and compare its state before
changing the address used by workers.

Before switching:
- Arena refuses `--host 0.0.0.0` without a vault, `--production` or `--allow-unauthenticated`. The last of these
  opens all of Arena, not only the ops routes. Use a vault plus `TQ_ARENA_OPS_OPEN=1`, or put a proxy in front that
  forwards only the ops paths.
- Behind a reverse proxy, every client appears as 127.0.0.1, and the loopback guard on `/api/observe` stops
  protecting it. Keep the proxy off that path, or have the watcher post to Arena directly.
- On SIGTERM, Arena drops open `/api/wait` long-polls after 5 s (`timeout_graceful_shutdown`, set only when Ops is on),
  and those clients get a 500. slots.py drops them at once. In both cases a waiting `slot claim --wait` re-polls in a
  loop until the board is back, and its wait is kept in the database.

## Rollback

The live board's SQLite database is never written by Arena. To roll back, stop the Arena Ops instance and start
`slots.service` again, or unset `SLOT_BOARD`. Claims made on Arena during a trial do not flow back, so tell the agents
to re-claim. To remove the feature, unset `TQ_ARENA_OPS`. The `ops_*` tables stay in `arena.duckdb`, unused.

## Differences from slots.py

- Bad query values (`/api/claim?id=x`) and non-object bodies answer 400 `{"error": ...}`. slots.py drops the
  connection without a response.
- The HTML board is at `/ops/slots`, not `/`.
- Exact-path routes ignore a query string. For example, `/api/tasks?x=1` answers here and returns 404 on slots.py.
- An unknown path returns Arena's 404 body (`{"detail": "Not Found"}`), not `{"error": "not found"}`.
- Machines live in the `ops_machines` table: the importer copies the live list; a fresh store starts empty and takes
  a seed file once (Machines). Nothing of a lab's machine list is in the code.
- Ids are `max(id) + 1`, the same as SQLite's integer primary key without AUTOINCREMENT.
- A new task id can reuse an id from the live board when that board's highest item is done and older than its latest
  20 done items: the GET API does not show it, so the importer cannot see it.
- The `ops_*` tables are created in every Arena database, even when `TQ_ARENA_OPS` is unset. They stay empty unless a seed
  file is present.
