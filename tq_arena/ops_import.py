"""Read-only import of the live slots board into tqArena Ops (for a shadow run, docs/ops-slots.md).

Only GET requests, and only to read endpoints that change nothing: never /api/wait (a long-poll on someone's wait) and
never /api/inbox with read=1 (that marks notices read). Writes go to an Arena data directory given explicitly, while
that Arena is stopped (DuckDB has one writer process).

  uv run python -m tq_arena.ops_import --from http://board-host:5003 --data-dir /path/to/shadow-data [--save snap.json]
  uv run python -m tq_arena.ops_import --load snap.json --data-dir /path/to/shadow-data
  uv run python -m tq_arena.ops_import --from http://board-host:5003 --dry-run
"""
import argparse
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .ops_store import guess_kind

READ_PATHS = ("/api/schedule", "/api/slots", "/api/tasks", "/api/status", "/api/inbox")
HISTORY_HOURS = 336  # the schedule's longest history window (the board keeps 2,000 ended claims at most per call)


class ReadOnlyBoard:
    """GET-only client; any other method, path or query is refused before a request is made."""

    def __init__(self, base, opener=None):
        self.base = base.rstrip("/")
        self.opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, path, **params):
        if path not in READ_PATHS:
            raise ValueError(f"refused: {path} is not a read-only board endpoint")
        if "read" in params or set(params) - {"hours", "agent"}:
            raise ValueError("refused: only hours= and agent= query parameters are allowed")
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, method="GET")
        assert req.get_method() == "GET"
        with self.opener.open(req, timeout=20) as r:
            body = r.read().decode()
        return json.loads(body)


def fetch_snapshot(base, opener=None):
    board = ReadOnlyBoard(base, opener)
    sched = board.get("/api/schedule", hours=HISTORY_HOURS)
    tasks = board.get("/api/tasks")
    status = board.get("/api/status")
    now = sched["now"]
    machines, claims, waits, obs = [], [], [], []
    for row in sched["slots"]:
        if not any(m["name"] == row["machine"] for m in machines):
            machines.append({"name": row["machine"], "desc": row["desc"],
                             "kind": guess_kind(row["machine"], row["desc"])})
        if row["state"] == "held":
            claims.append({"id": row["id"], "machine": row["machine"], "resource": row["resource"], "holder": row["holder"],
                           "task": row["task"], "claimed": row["since"], "expires": row["until"], "idle_since": row.get("idle_since")})
        for q in row.get("queue", []):
            waits.append({"id": q["wait"], "machine": row["machine"], "resource": row["resource"], "holder": q["holder"],
                          "task": q["task"], "hours": q["hours"], "created": now, "priority": 0 if q.get("owner") else 1})
        w = row.get("watch")
        if w and row["resource"] == "gpu":
            # the board does not expose `work` (non-service GPU processes); unclaimed work is the closest it shows
            obs.append({"machine": row["machine"], "at": w["at"], "procs": w["procs"], "util": w["util"],
                        "unclaimed": w["unclaimed"], "reachable": w["reachable"], "work": w["unclaimed"]})
    for h in sched["history"]:
        expired = h["note"] == "expired" and h["ended"] <= now
        claims.append({"id": h["id"], "machine": h["machine"], "resource": h["resource"], "holder": h["holder"], "task": h["task"],
                       "claimed": h["since"], "expires": h["ended"], "released": None if expired else h["ended"],
                       "release_note": None if expired else h["note"]})
    items = tasks["open"] + tasks["done"]
    names = sorted(({a["name"] for a in tasks["agents"]} | {t["owner"] for t in items} | {t["agent"] for t in items if t["agent"]} |
                    {c["holder"] for c in claims}) - {"any"})
    notices = {}
    for name in names:
        for n in board.get("/api/inbox", agent=name):
            notices[n["id"]] = dict(n, agent=name)
    return {"source": base, "fetched": time.time(), "board_now": now, "machines": machines, "claims": claims, "waits": waits,
            "tasks": items, "agents": tasks["agents"], "obs": obs, "notices": list(notices.values()), "status": status}


def main():
    ap = argparse.ArgumentParser(description="Copy the slots board's state into an Arena data directory (GET requests only)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--from", dest="board", help="board URL, e.g. http://board-host:5003")
    src.add_argument("--load", help="a snapshot saved earlier with --save")
    ap.add_argument("--data-dir", help="Arena data directory to import into (its Arena must be stopped)")
    ap.add_argument("--save", help="also write the snapshot as JSON")
    ap.add_argument("--dry-run", action="store_true", help="fetch and print counts only")
    a = ap.parse_args()
    snap = fetch_snapshot(a.board) if a.board else json.loads(Path(a.load).read_text())
    if a.save:
        Path(a.save).expanduser().parent.mkdir(parents=True, exist_ok=True)
        Path(a.save).expanduser().write_text(json.dumps(snap))
    counts = {k: len(v) for k, v in snap.items() if isinstance(v, list)}
    if a.dry_run or not a.data_dir:
        print(json.dumps(counts))
        return
    from .store import DuckDBStore
    store = DuckDBStore(Path(a.data_dir).expanduser() / "arena.duckdb")
    try:
        print(json.dumps(store.ops_import(snap)))
    finally:
        store.close()


if __name__ == "__main__":
    main()


def seed_from_schedule(schedule, host_names=()):
    """A seed file (TQ_ARENA_OPS_SEED) from a board's GET /api/schedule: machines only, no claims or history."""
    machines = []
    for row in schedule["slots"]:
        if not any(m["name"] == row["machine"] for m in machines):
            machines.append({"name": row["machine"], "desc": row["desc"], "kind": guess_kind(row["machine"], row["desc"])})
    return {"machines": machines, "host_names": sorted(host_names)}
