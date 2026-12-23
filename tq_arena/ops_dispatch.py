"""The dispatcher (after the reference board's dispatch.py) on the Arena Ops store.

Same rules: per watched machine (the machines fillers.json names), idle = no gpu claim, the watcher's latest sample
fresh (< 10 min), reachable, no unclaimed GPU work and < 5 % utilisation, for IDLE_MIN. Idle + a fitting queued gpu
item -> a notice to the item's owner (board inbox); a notice unanswered for HANDOFF_MIN -> the item's owner becomes
`any`. Idle + nothing fits -> the machine's filler from fillers.json (only when enabled there). An hourly status block
goes to the dispatcher log (/api/status). It never stops or kills anything.

Arena runs it inside the server (DuckDB has one writer process) when TQ_ARENA_OPS_DISPATCH=1, every
TQ_ARENA_OPS_DISPATCH_S seconds (300). Fillers: TQ_ARENA_OPS_FILLERS=<fillers.json>; with
TQ_ARENA_OPS_FILLERS_DRY_RUN=1 a filler is only logged ("filler dry run"), never started (a shadow board must not
start real work). The decision for each machine holds the store lock; the filler's ssh runs outside it.
"""
import json
import subprocess
import time

IDLE_MIN = 15
HANDOFF_MIN = 30


def log(st, now, machine, action, detail=""):
    with st._lock:
        st._x("INSERT INTO ops_dispatch_log VALUES (?,?,?,?,?)", [st._next_id("ops_dispatch_log"), now, machine, action, detail[:400]])


def gpu_idle(st, machine, now):
    with st._lock:
        o = st._x("SELECT ts, procs, util, unclaimed, reachable FROM ops_obs WHERE machine = ?", [machine])
        o = o[0] if o else None
        held = st._x("SELECT 1 FROM ops_claims WHERE machine = ? AND resource = 'gpu' AND released IS NULL AND expires > ?", [machine, now])
        quiet = bool(o) and bool(o[4]) and now - o[0] < 600 and not held and not json.loads(o[3]) and (o[2] is None or o[2] < 5)
        if quiet:
            st._x("INSERT INTO ops_idle VALUES (?, ?) ON CONFLICT(machine) DO NOTHING", [machine, now])
            since = st._x("SELECT since FROM ops_idle WHERE machine = ?", [machine])[0][0]
            return now - since >= IDLE_MIN * 60
        st._x("DELETE FROM ops_idle WHERE machine = ?", [machine])
        return False


def fitting(st, machine):
    return st._x("SELECT id, owner, title FROM ops_tasks WHERE state = 'queued' AND need_res = 'gpu' AND "
                 "need_machine IN ('any', ?, ?) ORDER BY priority, id", [st._kind(machine), machine])


def notify(st, now, machine, tid, owner, title, agora=None):
    item = f"q{tid}"
    with st._lock:
        last = st._x("SELECT ts FROM ops_notices WHERE item = ? AND agent = ? ORDER BY ts DESC LIMIT 1", [item, owner])
        if last and now - last[0][0] < HANDOFF_MIN * 60:
            return "waiting"
        if last:
            st._x("UPDATE ops_tasks SET owner = 'any', updated = ? WHERE id = ? AND state = 'queued'", [now, tid])
            log(st, now, machine, "handoff", f"{item} {owner} -> any (no answer in {HANDOFF_MIN} min)")
            return "handed off"
        text = f"{machine} is idle and {item} fits it: {title[:120]}. Take it with: SLOT_HOLDER={owner} task next {machine}"
        st._x("INSERT INTO ops_notices VALUES (?,?,?,?,?,?,NULL)", [st._next_id("ops_notices"), owner, item, machine, now, text])
        log(st, now, machine, "notice", f"{owner}: {item}")
    if agora:
        try:
            agora(owner, text)
        except Exception as e:  # the board inbox already holds the notice
            log(st, now, machine, "agora-failed", str(e)[:200])
    return "notified"


def run_filler(cfg, machine, runner=subprocess.run, dry_run=False):
    f = cfg.get(machine) or {}
    if not f.get("enabled") or not f.get("cmd"):
        return "no filler"
    if dry_run:
        return "filler dry run"
    if not f.get("ssh"):
        return "filler has no ssh target"
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", f["ssh"]]
    if f.get("check") and runner(ssh + [f["check"]], capture_output=True, timeout=30).returncode == 0:
        return "filler already running"
    r = runner(ssh + [f["cmd"]], capture_output=True, text=True, timeout=60)
    return "filler started" if r.returncode == 0 else f"filler start failed rc={r.returncode}"


def status(st, now, machines):
    hour = now - 3600
    rows = st._x("SELECT machine, action, count(*) FROM ops_dispatch_log WHERE ts >= ? GROUP BY machine, action", [hour])
    idle_runs = {m: n for m, a, n in rows if a == "idle"}
    t = {s: st._x("SELECT count(*) FROM ops_tasks WHERE state = ? AND updated >= ?", [s, hour])[0][0] for s in ("running", "done", "blocked")}
    return {"at": now, "idle_minutes": {m: 5 * idle_runs.get(m, 0) for m in machines},
            "items": {"started": t["running"], "done": t["done"], "blocked": t["blocked"]},
            "fillers_started": sum(n for m, a, n in rows if a == "filler started"),
            "notices": sum(n for m, a, n in rows if a == "notice"), "handoffs": sum(n for m, a, n in rows if a == "handoff")}


def dispatch(st, cfg, now=None, runner=subprocess.run, agora=None, machines=None, dry_run=False):
    now = now or time.time()
    out = {}
    machines = tuple(cfg) if machines is None else machines  # watched machines: the ones fillers.json names
    for m in machines:
        if not gpu_idle(st, m, now):
            out[m] = "busy"
            continue
        log(st, now, m, "idle")
        items = fitting(st, m)
        if items:
            tid, owner, title = items[0]
            out[m] = notify(st, now, m, tid, owner, title, agora) if owner != "any" else "queued for any (task next)"
        else:
            res = run_filler(cfg, m, runner, dry_run)
            log(st, now, m, res)
            out[m] = res
    with st._lock:
        if not st._x("SELECT 1 FROM ops_dispatch_log WHERE action = 'status' AND ts > ?", [now - 3600]):
            log(st, now, None, "status", json.dumps(status(st, now, machines)))
    return out
