"""One-off full copy of the slots board's history from its SQLite file into tqArena Ops (docs/ops-slots.md).

The file is opened read-only (`mode=ro` URI) and copied with SQLite's online backup into memory first, so the live
board's writer is held off for milliseconds only and never sees a write from here. Everything the GET import cannot
see comes over: all claims, waits with their creation times, every work-queue item, usage samples, notices, the
dispatcher log and its idle clocks. The machine list stays as the GET import (or the defaults) left it.

  uv run python -m tq_arena.ops_history --sqlite ~/slots/slots.sqlite3 --data-dir /path/to/shadow-data
"""
import argparse
import json
import sqlite3
from pathlib import Path

COLUMNS = {
    "claims": "id, machine, resource, holder, task, claimed, expires, released, release_note, idle_since",
    "waits": "id, machine, resource, holder, task, hours, created, claim_id, cancelled, priority",
    "tasks": "id, title, lane, owner, need_res, need_machine, est_hours, priority, gate, state, slot_id, agent, reason, result, "
             "evidence, created, updated",
    "agents": "name, last_seen, doing",
    "obs": "machine, at, procs, util, unclaimed, reachable, work",
    "obs_log": "machine, at, who, kind",
    "notices": "id, agent, item, machine, at, text, read",
    "dispatch_log": "id, at, machine, action, detail",
    "idle": "machine, since",
}
ORDER = {"claims": "id", "waits": "id", "tasks": "id", "agents": "name", "obs": "machine", "obs_log": "at", "notices": "id",
         "dispatch_log": "id", "idle": "machine"}


def read_sqlite(path):
    """{table: [rows]} from the board's SQLite file, read-only. Tables the board has not created yet come back empty."""
    src = sqlite3.connect(f"file:{Path(path).expanduser()}?mode=ro", uri=True, timeout=10)
    mem = sqlite3.connect(":memory:")
    try:
        src.backup(mem)
    finally:
        src.close()
    have = {r[0] for r in mem.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    have_cols = {t: {r[1] for r in mem.execute(f"PRAGMA table_info({t})")} for t in have}
    out = {}
    for table, cols in COLUMNS.items():
        if table not in have:
            out[table] = []
            continue
        # columns added by later board versions (idle_since, work, priority) may be missing in an old file
        sel = ", ".join(c if c in have_cols[table] else ("1" if c == "priority" else "NULL") for c in cols.split(", "))
        out[table] = mem.execute(f"SELECT {sel} FROM {table} ORDER BY {ORDER[table]}").fetchall()
    mem.close()
    return out


def main():
    ap = argparse.ArgumentParser(description="Copy the slots board's SQLite history into an Arena data directory (read-only)")
    ap.add_argument("--sqlite", required=True, help="the board's database, e.g. ~/slots/slots.sqlite3")
    ap.add_argument("--data-dir", required=True, help="Arena data directory (its Arena must be stopped)")
    a = ap.parse_args()
    tables = read_sqlite(a.sqlite)
    from .store import DuckDBStore
    store = DuckDBStore(Path(a.data_dir).expanduser() / "arena.duckdb")
    try:
        print(json.dumps(store.ops_copy_history(tables)))
    finally:
        store.close()


if __name__ == "__main__":
    main()
