"""Machine slots and work queue (tqArena Ops), used through DuckDBStore.

Same semantics as the reference slots board (slots.py): one holder per (machine, resource), claims expire
unless renewed, a FIFO wait queue per slot with owner-asked waits first, the watcher's GPU samples and idle release,
and the work queue (task add / next / done / block / requeue / heartbeat). Every method takes the store lock, so a
check-then-insert is atomic within the one Arena process. Ids are max + 1, like SQLite's integer primary key, so
imported ids stay valid.
"""
import json
import os
import time
from pathlib import Path

from .booking_store import BookingStore

OPS_SCHEMA = [
    "CREATE TABLE IF NOT EXISTS ops_machines(name TEXT PRIMARY KEY,descr TEXT,kind TEXT,ord INTEGER)",
    "CREATE TABLE IF NOT EXISTS ops_claims(id BIGINT PRIMARY KEY,machine TEXT,resource TEXT,holder TEXT,task TEXT,"
    "claimed DOUBLE,expires DOUBLE,released DOUBLE,release_note TEXT,idle_since DOUBLE)",
    "CREATE TABLE IF NOT EXISTS ops_waits(id BIGINT PRIMARY KEY,machine TEXT,resource TEXT,holder TEXT,task TEXT,hours DOUBLE,"
    "created DOUBLE,claim_id BIGINT,cancelled DOUBLE,priority INTEGER)",
    "CREATE TABLE IF NOT EXISTS ops_tasks(id BIGINT PRIMARY KEY,title TEXT,lane TEXT,owner TEXT,need_res TEXT,need_machine TEXT,"
    "est_hours DOUBLE,priority INTEGER,gate TEXT,state TEXT,slot_id BIGINT,agent TEXT,reason TEXT,result TEXT,evidence TEXT,"
    "created DOUBLE,updated DOUBLE)",
    "CREATE TABLE IF NOT EXISTS ops_agents(name TEXT PRIMARY KEY,last_seen DOUBLE,doing TEXT)",
    "CREATE TABLE IF NOT EXISTS ops_obs(machine TEXT PRIMARY KEY,ts DOUBLE,procs TEXT,util DOUBLE,unclaimed TEXT,reachable INTEGER,work TEXT)",
    "CREATE TABLE IF NOT EXISTS ops_obs_log(machine TEXT,ts DOUBLE,who TEXT,kind TEXT)",
    "CREATE TABLE IF NOT EXISTS ops_notices(id BIGINT PRIMARY KEY,agent TEXT,item TEXT,machine TEXT,ts DOUBLE,text TEXT,read DOUBLE)",
    "CREATE TABLE IF NOT EXISTS ops_dispatch_log(id BIGINT PRIMARY KEY,ts DOUBLE,machine TEXT,action TEXT,detail TEXT)",
    "CREATE TABLE IF NOT EXISTS ops_idle(machine TEXT PRIMARY KEY,since DOUBLE)",
    "CREATE TABLE IF NOT EXISTS ops_bookings(id TEXT PRIMARY KEY,task_id TEXT,machine TEXT,resource TEXT,"
    "starts DOUBLE,ends DOUBLE,state TEXT,node_id TEXT,claim_id BIGINT,lease_until DOUBLE,result TEXT)",
    "ALTER TABLE ops_bookings ADD COLUMN IF NOT EXISTS series_id TEXT",
    "CREATE TABLE IF NOT EXISTS ops_meta(key TEXT PRIMARY KEY,value TEXT)",
]
OPS_TABLES = ("ops_machines", "ops_claims", "ops_waits", "ops_tasks", "ops_agents", "ops_obs", "ops_obs_log", "ops_notices",
              "ops_dispatch_log", "ops_idle")

RESOURCES = {"gpu": "the GPU (one model process per GPU)", "cpu": "heavy CPU / RAM job (build, quantize, convert)"}
KINDS = ("any", "3090", "gb10", "5060ti", "mac")
OWNER, NORMAL = 0, 1
HOSTS = {"root"}  # a seed file adds its own host names (host_names)
IDLE_GRACE = 3600.0
BUSY_FRESH = 300.0
TASK_FIELDS = ("id", "title", "lane", "owner", "need_res", "need_machine", "est_hours", "priority", "gate", "state", "slot_id",
               "agent", "reason", "result", "evidence", "created", "updated")


def guess_kind(name, descr):
    d = (descr or "").lower()
    for key, kind in (("gb10", "gb10"), ("3090", "3090"), ("5060", "5060ti"), ("mac", "mac")):
        if key in d or key in name.lower():
            return kind
    return "cpu"


def _until(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def _tid(tid):
    return int(str(tid).lstrip("qQ"))


class OpsStore(BookingStore):
    def _ops_init(self, data_dir=None):
        """A fresh install has no machines. A seed file (TQ_ARENA_OPS_SEED, else <data dir>/ops-machines.json) fills an
        empty list once; it is never applied again, so later edits stay."""
        with self._lock:
            for statement in OPS_SCHEMA:
                self._db.execute(statement)
            seed = os.environ.get("TQ_ARENA_OPS_SEED") or (str(Path(data_dir) / "ops-machines.json") if data_dir else "")
            if (seed and os.path.isfile(seed) and not self._meta("seeded")
                    and not self._x("SELECT 1 FROM ops_machines LIMIT 1")):
                self.ops_seed(json.loads(Path(seed).read_text()), seed)

    def _meta(self, key):
        r = self._x("SELECT value FROM ops_meta WHERE key = ?", [key])
        return r[0][0] if r else None

    def _set_meta(self, key, value):
        self._x("INSERT INTO ops_meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", [key, value])

    def ops_seed(self, seed, source):
        machines = seed.get("machines") if isinstance(seed, dict) else None
        if not isinstance(machines, list) or not all(isinstance(m, dict) and isinstance(m.get("name"), str) for m in machines):
            raise ValueError(f"{source}: expected {{\"machines\": [{{\"name\", \"desc\", \"kind\"}}, ...]}}")
        with self._lock:
            self.ops_set_machines([(m["name"], m.get("desc", ""), m.get("kind") or guess_kind(m["name"], m.get("desc", "")))
                                   for m in machines])
            self._set_meta("host_names", json.dumps(sorted({str(h).lower() for h in seed.get("host_names", [])})))
            self._set_meta("seeded", source)

    def ops_add_machine(self, name, desc="", kind=""):
        name, desc = str(name).strip(), str(desc).strip()
        if not name or len(name) > 40 or any(c.isspace() for c in name):
            return 400, {"error": "machine name: 1-40 characters, no spaces (e.g. gpu-box)"}
        with self._lock:
            if self._known(name):
                return 409, {"error": f"machine {name} already exists"}
            order = self._x("SELECT coalesce(max(ord), -1) + 1 FROM ops_machines")[0][0]
            self._x("INSERT INTO ops_machines VALUES (?,?,?,?)", [name, desc[:120], kind or guess_kind(name, desc), order])
        return 201, {"name": name, "desc": desc[:120]}

    def _x(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, list(args)).fetchall()

    def _next_id(self, table):
        return self._x(f"SELECT coalesce(max(id), 0) + 1 FROM {table}")[0][0]

    # ---- machines ----
    def ops_set_machines(self, machines):
        with self._lock:
            self._x("DELETE FROM ops_machines")
            for i, (name, descr, kind) in enumerate(machines):
                self._x("INSERT INTO ops_machines VALUES (?,?,?,?)", [name, descr, kind, i])

    def ops_machines(self):
        return [(r[0], r[1]) for r in self._x("SELECT name, descr FROM ops_machines ORDER BY ord")]

    def _known(self, machine):
        return bool(self._x("SELECT 1 FROM ops_machines WHERE name = ?", [machine]))

    def _kind(self, machine):
        r = self._x("SELECT kind FROM ops_machines WHERE name = ?", [machine])
        return r[0][0] if r else ""

    def _bad_holder(self, holder):
        h = holder.strip()
        if not h:
            return "holder and task are required"
        if "@" in h or h.lower() in HOSTS | set(json.loads(self._meta("host_names") or "[]")) or self._known(h):
            return f"holder {h!r} is a user / host name: set SLOT_HOLDER to your agent's own name (e.g. worker5, build-agent)"
        return None

    # ---- claims and queue ----
    def ops_active(self, now=None):
        now = now or time.time()
        return self._x("SELECT id, machine, resource, holder, task, claimed, expires FROM ops_claims "
                       "WHERE released IS NULL AND expires > ? ORDER BY machine, resource", [now])

    def _gpu_work(self, machine, now):
        r = self._x("SELECT ts, work FROM ops_obs WHERE machine = ?", [machine])
        return json.loads(r[0][1] or "[]") if r and now - r[0][0] <= BUSY_FRESH else []

    def _queue(self, machine, resource):
        return self._x("SELECT id, holder, task, hours, priority FROM ops_waits WHERE machine = ? AND resource = ? "
                       "AND claim_id IS NULL AND cancelled IS NULL ORDER BY priority, id", [machine, resource])

    def ops_claim(self, machine, resource, holder, task, hours=4.0, now=None, _granting=False, adopt=False,
                  _booking=None, _expires=None):
        now = now or time.time()
        with self._lock:
            if not self._known(machine) or resource not in RESOURCES:
                return 400, {"error": f"machine must be one of {sorted(n for n, _ in self.ops_machines())}, resource one of {sorted(RESOURCES)}"}
            if not holder.strip() or not task.strip():
                return 400, {"error": "holder and task are required"}
            if not _granting and (err := self._bad_holder(holder)):
                return 400, {"error": err}
            hours = max(0.1, min(72.0, float(hours)))
            expires = _expires if _expires is not None else now + hours * 3600
            cur = self._x("SELECT id, holder, task, expires FROM ops_claims WHERE machine = ? AND resource = ? "
                          "AND released IS NULL AND expires > ?", [machine, resource, now])
            if cur:
                c = cur[0]
                return 409, {"error": "taken", "held_id": c[0], "holder": c[1], "task": c[2], "until": _until(c[3])}
            if self.ops_booking_overlap(machine, resource, now, expires, _booking):
                return 409, {"error": "booked", "hint": "Choose a duration that ends before the next booking"}
            busy = self._gpu_work(machine, now) if resource == "gpu" else []
            if busy and adopt:
                task = (task.strip() + " [adopted running work: pids " + ",".join(str(p.get("pid")) for p in busy) + "]")[:200]
            elif busy:
                return 409, {"error": "gpu busy", "work": [{"pid": p.get("pid"), "cmd": str(p.get("cmd", ""))[:100]} for p in busy],
                             "hint": "a process without a live claim still runs on this GPU; stop your own or slot claim --wait"}
            if not _granting and _booking is None and self._queue(machine, resource):
                return 409, {"error": "queued", "waiting": len(self._queue(machine, resource)),
                             "hint": "slot claim --wait joins the queue"}
            cid = self._next_id("ops_claims")
            self._x("INSERT INTO ops_claims(id, machine, resource, holder, task, claimed, expires) VALUES (?,?,?,?,?,?,?)",
                    [cid, machine, resource, holder.strip()[:60], task.strip()[:200], now, expires])
        return 200, {"id": cid, "machine": machine, "resource": resource, "until": _until(expires)}

    def ops_grant(self, now=None):
        """Give every free slot to the head of its queue. Returns [(wait_id, claim_id)] granted."""
        now = now or time.time()
        out = []
        with self._lock:
            for m, r in self._x("SELECT DISTINCT machine, resource FROM ops_waits WHERE claim_id IS NULL AND cancelled IS NULL"):
                q = self._queue(m, r)
                if not q:
                    continue
                wid, holder, task, hours, _ = q[0]
                code, body = self.ops_claim(m, r, holder, task, hours, now=now, _granting=True)
                if code == 200:
                    self._x("UPDATE ops_waits SET claim_id = ? WHERE id = ?", [body["id"], wid])
                    out.append((wid, body["id"]))
        return out

    def ops_wait(self, machine, resource, holder, task, hours=4.0, now=None, priority=NORMAL):
        now = now or time.time()
        with self._lock:
            if not self._known(machine) or resource not in RESOURCES or not holder.strip() or not task.strip():
                return 400, {"error": "machine / resource unknown, or holder / task missing"}
            if err := self._bad_holder(holder):
                return 400, {"error": err}
            priority = OWNER if int(priority) <= OWNER else NORMAL
            if not self._queue(machine, resource):
                code, body = self.ops_claim(machine, resource, holder, task, hours, now=now)
                if code == 200:
                    return 200, {"claim": body}
            wid = self._next_id("ops_waits")
            self._x("INSERT INTO ops_waits(id, machine, resource, holder, task, hours, created, priority) VALUES (?,?,?,?,?,?,?,?)",
                    [wid, machine, resource, holder.strip()[:60], task.strip()[:200], max(0.1, min(72.0, float(hours))), now, priority])
            self.ops_grant(now)
            return self.ops_wait_status(wid)

    def ops_wait_status(self, wid):
        with self._lock:
            r = self._x("SELECT machine, resource, claim_id, cancelled FROM ops_waits WHERE id = ?", [int(wid)])
            if not r:
                return 404, {"error": "no such wait"}
            machine, resource, claim_id, cancelled = r[0]
            if cancelled:
                return 200, {"wait": int(wid), "cancelled": True}
            if claim_id:
                c = self._x("SELECT id, machine, resource, expires FROM ops_claims WHERE id = ?", [claim_id])[0]
                return 200, {"claim": {"id": c[0], "machine": c[1], "resource": c[2], "until": _until(c[3])}}
            ids = [q[0] for q in self._queue(machine, resource)]
            return 200, {"wait": int(wid), "position": ids.index(int(wid)) + 1, "machine": machine, "resource": resource}

    def ops_bump(self, wid, priority=OWNER):
        with self._lock:
            n = self._x("UPDATE ops_waits SET priority = ? WHERE id = ? AND claim_id IS NULL AND cancelled IS NULL RETURNING id",
                        [OWNER if int(priority) <= OWNER else NORMAL, int(wid)])
            if not n:
                return 404, {"error": "no open wait with that id"}
            self.ops_grant()
            return self.ops_wait_status(wid)

    def ops_cancel(self, wid, holder):
        n = self._x("UPDATE ops_waits SET cancelled = ? WHERE id = ? AND holder = ? AND claim_id IS NULL AND cancelled IS NULL RETURNING id",
                    [time.time(), int(wid), holder.strip()])
        return (200, {"cancelled": int(wid)}) if n else (404, {"error": "no open wait with that id for that holder"})

    def ops_claim_status(self, cid, now=None):
        r = self._x("SELECT id, machine, resource, holder, task, expires, released, release_note FROM ops_claims WHERE id = ?",
                    [int(cid)])
        if not r:
            return 404, {"error": "no such claim"}
        r = r[0]
        live = r[6] is None and r[5] > (now or time.time())
        return 200, {"id": r[0], "machine": r[1], "resource": r[2], "holder": r[3], "task": r[4], "live": live,
                     "until": r[5], "note": r[7] or ("" if live else "expired"),
                     "waiting": len(self._queue(r[1], r[2]))}

    def ops_release(self, cid, holder, note="", now=None):
        with self._lock:
            if self.ops_booked_claim(cid):
                return 409, {"error": "Use the task booking to stop a node run"}
            n = self._x("UPDATE ops_claims SET released = ?, release_note = ? WHERE id = ? AND holder = ? AND released IS NULL RETURNING id",
                        [now or time.time(), note[:200], int(cid), holder.strip()])
            if n:
                self.ops_grant(now)
        return (200, {"released": int(cid)}) if n else (404, {"error": "no open claim with that id for that holder"})

    def ops_renew(self, cid, holder, hours=4.0, now=None):
        now = now or time.time()
        hours = max(0.1, min(72.0, float(hours)))
        expires = now + hours * 3600
        with self._lock:
            if self.ops_booked_claim(cid):
                return 409, {"error": "Node leases renew through the task booking"}
            found = self._x("SELECT machine, resource FROM ops_claims WHERE id = ? AND holder = ? AND released IS NULL AND expires > ?",
                            [int(cid), holder.strip(), now])
            if found and self.ops_booking_overlap(*found[0], now, expires):
                return 409, {"error": "booked", "hint": "Choose a duration that ends before the next booking"}
            n = self._x("UPDATE ops_claims SET expires = ? WHERE id = ? AND holder = ? AND released IS NULL AND expires > ? RETURNING id",
                        [expires, int(cid), holder.strip(), now])
        return (200, {"renewed": int(cid)}) if n else (404, {"error": "no live claim with that id for that holder"})

    # ---- watcher samples ----
    def ops_observe(self, machine, procs, util, services=(), reachable=True, now=None):
        now = now or time.time()
        svc = [(sv, None, False) if isinstance(sv, str) else (sv.get("match", ""), sv.get("owner"), bool(sv.get("blocks"))) for sv in services]
        svc = [x for x in svc if x[0]]
        is_svc = lambda p: any(m in p.get("cmd", "") for m, _, _ in svc)
        blocking = [p for p in procs if any(m in p.get("cmd", "") for m, _, b in svc if b)]
        work = [p for p in procs if not is_svc(p)]
        service_owners = sorted({o or "service" for m, o, _ in svc if any(m in p.get("cmd", "") for p in procs)})
        with self._lock:
            held = self._x("SELECT id, holder, idle_since FROM ops_claims WHERE machine = ? AND resource = 'gpu' AND released IS NULL "
                           "AND expires > ?", [machine, now])
            held = held[0] if held else None
            released = []
            unclaimed = [] if held else work
            if held and reachable:
                busy = bool(work) or (util is not None and util >= 5)
                if busy:
                    self._x("UPDATE ops_claims SET idle_since = NULL WHERE id = ?", [held[0]])
                elif held[2] is None:
                    self._x("UPDATE ops_claims SET idle_since = ? WHERE id = ?", [now, held[0]])
                elif now - held[2] >= IDLE_GRACE:
                    self._x("UPDATE ops_claims SET released = ?, release_note = ? WHERE id = ?",
                            [now, "auto-released by the watcher: GPU idle since " + time.strftime("%H:%M", time.localtime(held[2])), held[0]])
                    released.append(held[0])
                    self.ops_grant(now)
            if reachable:
                who, kind = (held[1], "claim") if held else (",".join(service_owners), "service") if service_owners else \
                    ("unclaimed", "unclaimed") if work else ("idle", "idle")
                self._x("INSERT INTO ops_obs_log VALUES (?,?,?,?)", [machine, now, who, kind])
                self._x("DELETE FROM ops_obs_log WHERE ts < ?", [now - 14 * 86400])
            self._x("INSERT INTO ops_obs(machine, ts, procs, util, unclaimed, reachable, work) VALUES (?,?,?,?,?,?,?) "
                    "ON CONFLICT(machine) DO UPDATE SET ts = excluded.ts, procs = excluded.procs, util = excluded.util, "
                    "unclaimed = excluded.unclaimed, reachable = excluded.reachable, work = excluded.work",
                    [machine, now, json.dumps(procs), util, json.dumps(unclaimed), int(reachable), json.dumps(work + blocking)])
        return {"unclaimed": unclaimed, "released": released}

    def ops_usage(self, hours=24.0, now=None, sample_s=120.0):
        now = now or time.time()
        since = now - float(hours) * 3600
        out = {}
        for m, who, kind, n in self._x("SELECT machine, who, kind, count(*) FROM ops_obs_log WHERE ts >= ? GROUP BY machine, who, kind "
                                       "ORDER BY machine, who, kind", [since]):
            d = out.setdefault(m, {"samples": 0, "used_samples": 0, "by": []})
            d["samples"] += n
            d["used_samples"] += n if kind in ("claim", "service") else 0
            d["by"].append({"who": who, "kind": kind, "hours": round(n * sample_s / 3600, 2)})
        for m, d in out.items():
            d["used_share"] = round(d.pop("used_samples") / d["samples"], 3) if d["samples"] else 0.0
            d["by"].sort(key=lambda b: -b["hours"])
            hourly = {}
            for at, kind in self._x("SELECT ts, kind FROM ops_obs_log WHERE machine = ? AND ts >= ?", [m, since]):
                h = int((at - since) // 3600)
                c = hourly.setdefault(h, [0, 0]); c[1] += 1; c[0] += kind in ("claim", "service")
            d["hourly_used"] = [round(hourly[h][0] / hourly[h][1], 2) if h in hourly else None for h in range(int(float(hours)))]
        return {"now": now, "hours": float(hours), "machines": out}

    def ops_schedule(self, now=None, history=30, hours=None):
        now = now or time.time()
        with self._lock:
            held = {(r[1], r[2]): r for r in self.ops_active(now)}
            rows = []
            for m, desc in self.ops_machines():
                for res in RESOURCES:
                    r = held.get((m, res))
                    rows.append({"machine": m, "desc": desc, "resource": res, "state": "held" if r else "free",
                                 "id": r[0] if r else None, "holder": r[3] if r else None, "task": r[4] if r else None,
                                 "since": r[5] if r else None, "until": r[6] if r else None})
            sel = "SELECT id, machine, resource, holder, task, claimed, coalesce(released, expires), release_note FROM ops_claims "
            ended = self._x(sel + "WHERE (released IS NOT NULL OR expires <= ?) AND coalesce(released, expires) >= ? ORDER BY id DESC LIMIT 2000",
                            [now, now - float(hours) * 3600]) if hours else \
                self._x(sel + "WHERE released IS NOT NULL OR expires <= ? ORDER BY id DESC LIMIT ?", [now, history])
            hist = [{"id": r[0], "machine": r[1], "resource": r[2], "holder": r[3], "task": r[4], "since": r[5], "ended": r[6],
                     "note": r[7] or "expired"} for r in ended]
            obs = {r[0]: r for r in self._x("SELECT machine, ts, procs, util, unclaimed, reachable FROM ops_obs")}
            idle = {r[0]: r[1] for r in self._x("SELECT id, idle_since FROM ops_claims WHERE idle_since IS NOT NULL AND released IS NULL")}
            for row in rows:
                o = obs.get(row["machine"])
                row["watch"] = None if not o else {"at": o[1], "procs": json.loads(o[2]), "util": o[3],
                                                   "unclaimed": json.loads(o[4]) if row["resource"] == "gpu" else [], "reachable": bool(o[5])}
                row["idle_since"] = idle.get(row["id"]) if row["id"] else None
                row["queue"] = [{"wait": q[0], "holder": q[1], "task": q[2], "hours": q[3], "owner": q[4] == OWNER}
                                for q in self._queue(row["machine"], row["resource"])]
        return {"now": now, "slots": rows, "history": hist}

    # ---- work queue ----
    def _task(self, tid):
        r = self._x(f"SELECT {', '.join(TASK_FIELDS)} FROM ops_tasks WHERE id = ?", [_tid(tid)])
        if not r:
            return None
        d = dict(zip(TASK_FIELDS, r[0]))
        d["id"] = f"q{d['id']}"
        return d

    def ops_task_add(self, title, lane, owner="any", need_res="gpu", need_machine="any", est_hours=2.0, priority=2, gate="", now=None,
                     state="queued", reason=None):
        now = now or time.time()
        if not title.strip() or not lane.strip() or not gate.strip():
            return 400, {"error": "title, lane and gate ('done when') are required"}
        with self._lock:
            if need_res not in RESOURCES or not (need_machine in KINDS or self._known(need_machine)):
                return 400, {"error": f"need_res one of {sorted(RESOURCES)}; need_machine any / 3090 / gb10 / 5060ti / mac or a machine"}
            tid = self._next_id("ops_tasks")
            self._x("INSERT INTO ops_tasks(id, title, lane, owner, need_res, need_machine, est_hours, priority, gate, state, reason, "
                    "created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [tid, title.strip()[:200], lane.strip()[:60], owner.strip()[:60] or "any", need_res, need_machine,
                     max(0.1, min(72.0, float(est_hours))), max(0, min(9, int(priority))), gate.strip()[:400], state, reason, now, now])
            return 200, self._task(tid)

    def ops_task_next(self, agent, machine, now=None):
        now = now or time.time()
        with self._lock:
            if not self._known(machine) or not agent.strip():
                return 400, {"error": "agent and a known machine are required"}
            r = self._x("SELECT id, need_res, est_hours, title FROM ops_tasks WHERE state = 'queued' AND owner IN (?, 'any') AND "
                        "need_machine IN ('any', ?, ?) ORDER BY priority, id LIMIT 1", [agent.strip(), self._kind(machine), machine])
            if not r:
                return 404, {"error": "no queued item fits this agent on this machine"}
            tid, need_res, est_hours, title = r[0]
            code, c = self.ops_claim(machine, need_res, agent.strip(), f"q{tid}: {title}"[:200], est_hours, now=now)
            if code != 200:
                return 409, {"error": "slot not free", "item": f"q{tid}", "slot": c}
            self._x("UPDATE ops_tasks SET state = 'running', slot_id = ?, agent = ?, updated = ? WHERE id = ?", [c["id"], agent.strip(), now, tid])
            self.ops_heartbeat(agent, f"q{tid}", now)
            return 200, {"item": self._task(tid), "claim": c}

    def _finish(self, tid, agent, state, now, **f):
        with self._lock:
            t = self._task(tid)
            if not t:
                return 404, {"error": "no such item"}
            if t["state"] == "running" and t["agent"] != agent.strip():
                return 403, {"error": f"{t['id']} runs under {t['agent']}"}
            sets = ", ".join(f"{k} = ?" for k in f)
            self._x(f"UPDATE ops_tasks SET state = ?, {sets}, updated = ? WHERE id = ?", [state, *f.values(), now, _tid(tid)])
            if t["slot_id"] and t["state"] == "running":
                self.ops_release(t["slot_id"], agent, (f.get("result") or f.get("reason") or state)[:200])
            return 200, self._task(tid)

    def ops_task_done(self, tid, agent, result, evidence="", now=None):
        if not result.strip():
            return 400, {"error": "a result line is required"}
        return self._finish(tid, agent, "done", now or time.time(), result=result.strip()[:400], evidence=evidence.strip()[:300])

    def ops_task_block(self, tid, agent, reason, now=None):
        if not reason.strip():
            return 400, {"error": "a reason is required"}
        return self._finish(tid, agent, "blocked", now or time.time(), reason=reason.strip()[:400])

    def ops_task_requeue(self, tid, now=None):
        n = self._x("UPDATE ops_tasks SET state = 'queued', slot_id = NULL, agent = NULL, reason = NULL, updated = ? WHERE id = ? "
                    "AND state = 'blocked' RETURNING id", [now or time.time(), _tid(tid)])
        return (200, self._task(tid)) if n else (404, {"error": "only a blocked item can be queued again"})

    def ops_heartbeat(self, agent, doing="", now=None):
        name, doing = agent.strip(), doing[:200]
        with self._lock:
            old = self._x("SELECT doing FROM ops_agents WHERE name = ?", [name])
            if old:
                self._x("UPDATE ops_agents SET last_seen = ?, doing = ? WHERE name = ?", [now or time.time(), doing or old[0][0], name])
            else:
                self._x("INSERT INTO ops_agents VALUES (?,?,?)", [name, now or time.time(), doing])
        return 200, {"agent": name}

    def ops_tasks(self, include_done=20):
        with self._lock:
            open_ = [self._task(r[0]) for r in self._x("SELECT id FROM ops_tasks WHERE state != 'done' ORDER BY priority, id")]
            done = [self._task(r[0]) for r in self._x("SELECT id FROM ops_tasks WHERE state = 'done' ORDER BY updated DESC LIMIT ?", [include_done])]
            agents = [dict(zip(("name", "last_seen", "doing"), r)) for r in self._x("SELECT name, last_seen, doing FROM ops_agents ORDER BY name")]
        return {"open": open_, "done": done, "agents": agents}

    def ops_board_md(self, now=None):
        now = now or time.time()
        t = self.ops_tasks()
        out = [f"# Work queue (generated {time.strftime('%Y-%m-%d %H:%M', time.localtime(now))} from the slots board; do not edit by hand)", "",
               "| Item | P | Lane | Owner | Needs | State | Done when |", "|---|---|---|---|---|---|---|"]
        cell = lambda x: str(x or "").replace("|", "/").replace("\n", " ")
        for i in t["open"]:
            st = i["state"] + (f" ({i['agent']}, slot #{i['slot_id']})" if i["state"] == "running" else "") + \
                (f": {i['reason']}" if i["state"] == "blocked" else "")
            out.append(f"| {i['id']} {cell(i['title'])} | P{i['priority']} | {cell(i['lane'])} | {cell(i['owner'])} | "
                       f"{i['need_res']} {i['need_machine']} ~{i['est_hours']:g} h | {cell(st)} | {cell(i['gate'])} |")
        if t["done"]:
            out += ["", "## Done (latest)", "", "| Item | Lane | By | Result | Evidence |", "|---|---|---|---|---|"]
            out += [f"| {i['id']} {cell(i['title'])} | {cell(i['lane'])} | {cell(i['agent'])} | {cell(i['result'])} | {cell(i['evidence'])} |"
                    for i in t["done"]]
        return "\n".join(out) + "\n"

    # ---- dispatcher outputs (written by the dispatcher, read by `task inbox` and /api/status) ----
    def ops_inbox(self, agent, mark_read=False):
        with self._lock:
            rows = self._x("SELECT id, item, machine, ts, text, read FROM ops_notices WHERE agent = ? ORDER BY ts DESC LIMIT 50", [agent])
            if mark_read:
                self._x("UPDATE ops_notices SET read = ? WHERE agent = ? AND read IS NULL", [time.time(), agent])
        return [dict(zip(("id", "item", "machine", "at", "text", "read"), r)) for r in rows]

    def ops_status(self):
        r = self._x("SELECT detail FROM ops_dispatch_log WHERE action = 'status' ORDER BY ts DESC LIMIT 1")
        return json.loads(r[0][0]) if r else {}

    # ---- import (a snapshot from tq_arena.ops_import.fetch_snapshot) ----
    def ops_import(self, snap):
        """Replace every ops_* table with a snapshot of the live board; ids are kept so agents' claim ids stay valid."""
        with self._lock:
            if self._x("SELECT 1 FROM ops_bookings LIMIT 1"):
                raise ValueError("Import into a separate Ops database to preserve existing bookings and claim IDs")
            self._db.execute("BEGIN")
            try:
                for table in OPS_TABLES:
                    self._db.execute(f"DELETE FROM {table}")
                for i, m in enumerate(snap["machines"]):
                    self._db.execute("INSERT INTO ops_machines VALUES (?,?,?,?)", [m["name"], m["desc"], m["kind"], i])
                for c in snap["claims"]:
                    self._db.execute("INSERT INTO ops_claims VALUES (?,?,?,?,?,?,?,?,?,?)",
                                     [c["id"], c["machine"], c["resource"], c["holder"], c["task"], c["claimed"], c["expires"],
                                      c.get("released"), c.get("release_note"), c.get("idle_since")])
                for w in snap["waits"]:
                    self._db.execute("INSERT INTO ops_waits VALUES (?,?,?,?,?,?,?,?,?,?)",
                                     [w["id"], w["machine"], w["resource"], w["holder"], w["task"], w["hours"], w["created"],
                                      None, None, w["priority"]])
                for t in snap["tasks"]:
                    self._db.execute(f"INSERT INTO ops_tasks({', '.join(TASK_FIELDS)}) VALUES ({','.join('?' * len(TASK_FIELDS))})",
                                     [_tid(t["id"]), *(t[k] for k in TASK_FIELDS[1:])])
                for a in snap["agents"]:
                    self._db.execute("INSERT INTO ops_agents VALUES (?,?,?)", [a["name"], a["last_seen"], a["doing"]])
                for o in snap["obs"]:
                    self._db.execute("INSERT INTO ops_obs VALUES (?,?,?,?,?,?,?)",
                                     [o["machine"], o["at"], json.dumps(o["procs"]), o["util"], json.dumps(o["unclaimed"]),
                                      int(o["reachable"]), json.dumps(o["work"])])
                for n in snap["notices"]:
                    self._db.execute("INSERT INTO ops_notices VALUES (?,?,?,?,?,?,?)",
                                     [n["id"], n["agent"], n["item"], n["machine"], n["at"], n["text"], n["read"]])
                if snap.get("status"):
                    self._db.execute("INSERT INTO ops_dispatch_log VALUES (1,?,NULL,'status',?)",
                                     [snap["status"].get("at", time.time()), json.dumps(snap["status"])])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return {k: len(v) for k, v in snap.items() if isinstance(v, list)}

    def ops_copy_history(self, tables):
        """Replace every ops_* table except the machine list with rows read from the slots board's SQLite file
        (tq_arena.ops_history.read_sqlite): all claims, waits, items, usage samples, notices and dispatcher log,
        with their ids, so new ids continue after the board's."""
        cols = {"claims": 10, "waits": 10, "tasks": 17, "agents": 3, "obs": 7, "obs_log": 4, "notices": 7, "dispatch_log": 5, "idle": 2}
        with self._lock:
            if self._x("SELECT 1 FROM ops_bookings LIMIT 1"):
                raise ValueError("Import into a separate Ops database to preserve existing bookings and claim IDs")
            self._db.execute("BEGIN")
            try:
                for name, n in cols.items():
                    self._db.execute(f"DELETE FROM ops_{name}")
                    rows = tables.get(name, [])
                    if rows:
                        self._db.executemany(f"INSERT INTO ops_{name} VALUES ({','.join('?' * n)})", [list(r) for r in rows])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return {name: len(tables.get(name, [])) for name in cols}
