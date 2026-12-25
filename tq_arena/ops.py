"""tqArena Ops: the machine-slots board and work queue, API-compatible with an existing slots board (slots.py), so the
agents' `slot` and `task` CLIs work unchanged with SLOT_BOARD pointing at Arena. See docs/ops-slots.md.

Off unless TQ_ARENA_OPS=1. The CLIs carry no Arena login: with a credential vault configured, their routes answer only
when TQ_ARENA_OPS_OPEN=1 also exempts them (the same trust model as the slots board: LAN, no auth). Bodies are written
with json.dumps defaults and errors as {"error": ...}, byte for byte like slots.py, since agents' scripts grep them.
"""
import asyncio
import html
import json
import logging
import os
import time
import urllib.parse

from fastapi import APIRouter, Request
from fastapi.responses import Response

from . import ops_dispatch
from .ops_store import NORMAL, OWNER, RESOURCES

GET_PATHS = ("/api/slots", "/api/schedule", "/api/claim", "/api/wait", "/api/usage", "/api/inbox", "/api/status",
             "/api/tasks", "/api/tasks.md", "/ops/slots")
POST_PATHS = ("/api/claim", "/api/release", "/api/wait", "/api/observe", "/api/bump", "/api/cancel", "/api/renew")
BOOKING_STATE = {"booked": "Reserved", "running": "In use", "stopping": "Stopping", "lease lost": "Connection lost"}  # shown on the page
TASK_OPS = ("add", "next", "done", "block", "requeue", "heartbeat")


def enabled():
    return os.environ.get("TQ_ARENA_OPS") == "1"


def is_open_path(path):
    """True for an ops route that the vault lets through without a login (TQ_ARENA_OPS_OPEN=1)."""
    if not enabled() or os.environ.get("TQ_ARENA_OPS_OPEN") != "1":
        return False
    return path in GET_PATHS or path in POST_PATHS or path.startswith("/api/task/") and path[len("/api/task/"):] in TASK_OPS


def reply(code, body, ctype="application/json"):
    return Response(body if isinstance(body, str) else json.dumps(body), status_code=code, media_type=ctype)


def query(req):
    return dict(urllib.parse.parse_qsl(req.url.query))


class Ops:
    TICK_S = 15.0

    def __init__(self, server):
        self.s = server
        self.changed = asyncio.Event()

    @property
    def store(self):
        return self.s.get_raw_store()

    def notify(self):
        self.changed.set()
        self.changed = asyncio.Event()

    def start(self):
        tick = asyncio.create_task(self.tick())
        if os.environ.get("TQ_ARENA_OPS_DISPATCH") != "1":
            return tick
        disp = asyncio.create_task(self.dispatch_loop(float(os.environ.get("TQ_ARENA_OPS_DISPATCH_S", "300"))))
        tick.add_done_callback(lambda _: disp.cancel())  # the lifespan cancels the tick; the dispatcher goes with it
        return tick

    def dispatch_once(self, now=None):
        path = os.environ.get("TQ_ARENA_OPS_FILLERS")
        cfg = json.loads(open(path).read()) if path and os.path.exists(path) else {}
        out = ops_dispatch.dispatch(self.store, cfg, now=now, dry_run=os.environ.get("TQ_ARENA_OPS_FILLERS_DRY_RUN") == "1")
        lanes = os.environ.get("TQ_ARENA_OPS_LANES_OUT")  # the served lanes board, regenerated from the queue each run
        if lanes:
            with open(lanes + ".tmp", "w") as f:
                f.write("> Generated from the work queue on the slots board (/api/tasks.md); edit with `task`, not by hand.\n\n"
                        + self.store.ops_board_md())
            os.replace(lanes + ".tmp", lanes)
        return out

    async def dispatch_loop(self, every):
        while True:
            await asyncio.sleep(every)
            try:
                out = await asyncio.to_thread(self.dispatch_once)
                logging.getLogger(__name__).info("ops dispatch %s", json.dumps(out))
            except Exception:
                logging.getLogger(__name__).exception("ops dispatch failed")

    async def tick(self):  # expiries free slots without a request: hand them to the queue heads
        while True:
            await asyncio.sleep(self.TICK_S)
            try:
                if self.store.ops_grant():
                    self.notify()
            except Exception:  # a failed round must not stop later hand-overs
                logging.getLogger(__name__).exception("ops tick failed")

    async def wait_poll(self, wid, timeout):
        end = time.time() + min(900.0, float(timeout))
        while True:
            code, body = self.store.ops_wait_status(wid)
            left = end - time.time()
            if code != 200 or "claim" in body or body.get("cancelled") or left <= 0:
                return code, body
            try:
                await asyncio.wait_for(self.changed.wait(), min(left, 30))
            except asyncio.TimeoutError:
                pass

    def post(self, path, d, client):
        st = self.store
        if path == "/api/claim":
            return st.ops_claim(d.get("machine", ""), d.get("resource", "gpu"), d.get("holder", ""), d.get("task", ""),
                                d.get("hours", 4), adopt=bool(d.get("adopt")))
        if path == "/api/release":
            return st.ops_release(d.get("id", 0), d.get("holder", ""), d.get("note", ""))
        if path == "/api/wait":
            return st.ops_wait(d.get("machine", ""), d.get("resource", "gpu"), d.get("holder", ""), d.get("task", ""),
                               d.get("hours", 4), priority=d.get("priority", NORMAL))
        if path == "/api/observe":
            if client != "127.0.0.1":  # only the watcher on this host may report what GPUs run
                return 403, {"error": "observe is local only"}
            return 200, st.ops_observe(d.get("machine", ""), d.get("procs", []), d.get("util"), d.get("services", []),
                                       bool(d.get("reachable", True)))
        if path == "/api/bump":
            return st.ops_bump(d.get("id", 0), d.get("priority", OWNER))
        if path == "/api/cancel":
            return st.ops_cancel(d.get("id", 0), d.get("holder", ""))
        if path == "/api/renew":
            return st.ops_renew(d.get("id", 0), d.get("holder", ""), d.get("hours", 4))
        op, a = path[len("/api/task/"):], d.get("agent", "")
        run = {"add": lambda: st.ops_task_add(d.get("title", ""), d.get("lane", ""), d.get("owner", "any"), d.get("need_res", "gpu"),
                                              d.get("need_machine", "any"), d.get("est_hours", 2), d.get("priority", 2), d.get("gate", "")),
               "next": lambda: st.ops_task_next(a, d.get("machine", "")),
               "done": lambda: st.ops_task_done(d.get("id", 0), a, d.get("result", ""), d.get("evidence", "")),
               "block": lambda: st.ops_task_block(d.get("id", 0), a, d.get("reason", "")),
               "requeue": lambda: st.ops_task_requeue(d.get("id", 0)),
               "heartbeat": lambda: st.ops_heartbeat(a, d.get("doing", ""))}.get(op)
        return run() if run else (404, {"error": "unknown task op"})

    def page(self):
        """The machine list. The page asks for itself again every 30 s and swaps the tables, so a form keeps what was typed."""
        now = time.time()
        held = {(r[1], r[2]): r for r in self.store.ops_active(now)}
        fmt = lambda t: time.strftime("%a %H:%M", time.localtime(t))
        booking_time = lambda t: time.strftime("%b %d %H:%M", time.localtime(t))

        def cell(label, text):
            return f'<td data-label="{label}">{html.escape(str(text))}</td>' if text else "<td></td>"

        def table(heads, rows, none):
            head = "".join(f"<th>{h}</th>" for h in heads)
            return f'<div class=box><table><tr>{head}</tr>{"".join(rows) or f"<tr><td colspan={len(heads)}>{none}</td></tr>"}</table></div>'

        rows = []
        for m, desc in self.store.ops_machines():
            for res in RESOURCES:
                r = held.get((m, res))
                state = '<td><span class=status data-state=setup>In use</span></td>' if r else '<td><span class=status data-state=ready>Free</span></td>'
                rows.append(f"<tr><td><b>{html.escape(m)}</b> <span class='mute small'>{html.escape(desc)}</span></td>{cell('Resource', res.upper())}{state}"
                            + (cell("Taken by", r[3]) + cell("For", r[4]) + cell("Since", fmt(r[5])) + cell("Until", fmt(r[6])) + cell("Claim", f"#{r[0]}")
                               if r else "<td></td>" * 5) + "</tr>")
        upcoming = [f"<tr><td><b>{html.escape(b['machine'])}</b></td>{cell('Resource', b['resource'].upper())}"
                    + cell("Starts", booking_time(b["starts"])) + cell("Ends", booking_time(b["ends"])) + cell("State", BOOKING_STATE.get(b["state"], b["state"]))
                    + f"<td><a target=_top href=\"/?task={html.escape(b['task_id'], quote=True)}\">Open task</a></td></tr>"
                    for b in self.store.ops_bookings(now=now)]
        hist = [f"<tr><td><b>{html.escape(h['machine'])}</b></td>{cell('Resource', h['resource'].upper())}" + cell("Taken by", h["holder"]) + cell("For", h["task"])
                + cell("Since", fmt(h["since"])) + cell("Ended", fmt(h["ended"])) + cell("Note", h["note"]) + cell("Claim", f"#{h['id']}") + "</tr>"
                for h in self.store.ops_schedule(now, history=15)["history"]]
        machines = table(["Machine", "Resource", "State", "Taken by", "For", "Since", "Until", "Claim"], rows, "") if rows else \
            '<div id=empty class=empty-state><p><b>No machines yet: add one.</b> Then agents can take turns on it, and you can book it for a task.</p></div>'
        return f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1">
<title>Machines - tqArena</title><link rel="icon" type="image/svg+xml" href="/static/ui/icon.svg">
<link rel=stylesheet href="/static/ui/theme.css"><link rel=stylesheet href="/static/ui/ui.css"><link rel=stylesheet href="/static/ui/task-bar.css"><link rel=stylesheet href="/static/ui/tasks.css"><script src="/static/ui/theme.js"></script>
</head><body><div id=notice hidden></div><header id=tasksHeader></header><main id=view role=tabpanel aria-label=Machines class=board-page>
<div class=section-head><div><h2>Machines</h2><p class=help>One agent or person at a time uses the GPU or the CPU of a machine.</p></div>
<button id=add class=pri data-icon=plus>Add a machine</button></div>
<section aria-label="Machines now" data-part>{machines}</section>
<section aria-label="Coming up" data-part><h3>Coming up</h3>{table(["Machine", "Resource", "Starts", "Ends", "State", "Task"], upcoming, "Nothing booked")}</section>
<section aria-label="Before" data-part><h3>Before</h3>{table(["Machine", "Resource", "Taken by", "For", "Since", "Ended", "Note", "Claim"], hist, "Nothing yet")}</section>
<details class=fold><summary>For agents and scripts</summary><p class=help>Take a machine before heavy work and give it back after: <code>slot claim gpu-box gpu "task"</code>, then <code>slot release ID</code>.
A claim ends by itself unless it is renewed. A first list of machines can come from the file in <code>TQ_ARENA_OPS_SEED</code>, see docs/ops-slots.md.</p></details>
</main>
<dialog id=machineDialog class=small aria-labelledby=machineTitle><div class=dialog-head><h2 id=machineTitle>Add a machine</h2><button type=button class="icon ghost" data-icon=close data-close aria-label=Close></button></div>
<form id=addMachine class=stack><label class=field><span>Machine name</span><input name=name required placeholder="gpu-box" autocomplete=off></label>
<label class=field><span>Description</span><input name=desc placeholder="GPU box, 24 GB" autocomplete=off></label>
<p id=addMsg class=field-error role=alert data-icon=warn hidden></p>
<div class=dialog-actions><button type=button data-close>Cancel</button><button class=pri type=submit>Add machine</button></div></form></dialog>
<script src="/static/ui/ui.js"></script><script src="/static/ui/task-bar.js"></script><script src="/static/ui/tasks.js"></script><script>
arenaTasks.header("machines");
const box=document.getElementById("machineDialog"),form=document.getElementById("addMachine"),problem=document.getElementById("addMsg");
async function redraw(){{const page=new DOMParser().parseFromString(await (await fetch("/ops/slots")).text(),"text/html"),now=[...document.querySelectorAll("[data-part]")];
page.querySelectorAll("[data-part]").forEach((part,i)=>{{if(now[i]&&now[i].innerHTML!==part.innerHTML)now[i].replaceWith(part);}});}}
setInterval(()=>redraw().catch(()=>{{}}),30000);
document.getElementById("add").onclick=()=>{{form.reset();problem.hidden=true;box.showModal();}};
if(location.hash==="#add")document.getElementById("add").click();  // from the calendar without machines
for(const button of box.querySelectorAll("[data-close]"))button.onclick=()=>box.close();
form.onsubmit=async event=>{{event.preventDefault();problem.hidden=true;
try{{await arenaTasks.api("POST","/api/machines",{{name:form.elements.name.value,desc:form.elements.desc.value}});await redraw();box.close();ui.notice("Machine added.");}}
catch(error){{problem.textContent=error.message;problem.hidden=false;}}}};
</script></body></html>"""


def install(server):
    if not enabled():
        return None
    from .local_owner import host_routes  # it needs auth.py, which needs this module
    ops = Ops(server)
    router = APIRouter()

    def guarded(fn):
        try:
            return reply(*fn())
        except (ValueError, TypeError, AttributeError) as exc:
            return reply(400, {"error": str(exc)})

    @router.get("/api/slots")
    async def slots():
        return reply(200, [dict(zip(("id", "machine", "resource", "holder", "task", "claimed", "expires"), r)) for r in ops.store.ops_active()])

    @router.get("/api/schedule")  # ?hours=N: the whole release history of the last N hours (default: the last 30)
    async def schedule(req: Request):
        q = query(req)
        return guarded(lambda: (200, ops.store.ops_schedule(hours=float(q["hours"]) if q.get("hours") else None)))

    @router.get("/api/claim")  # ?id=N: is my claim still mine (the watcher may have released it)
    async def claim_status(req: Request):
        return guarded(lambda: ops.store.ops_claim_status(query(req).get("id", 0)))

    @router.get("/api/wait")  # long-poll: returns as soon as the wait is granted, or after `timeout` s
    async def wait_poll(req: Request):
        q = query(req)
        try:
            return reply(*await ops.wait_poll(q.get("id", 0), q.get("timeout", 600)))
        except (ValueError, TypeError) as exc:
            return reply(400, {"error": str(exc)})

    @router.get("/api/usage")
    async def usage(req: Request):
        return guarded(lambda: (200, ops.store.ops_usage(min(336.0, float(query(req).get("hours", 24))))))

    @router.get("/api/inbox")  # ?agent=NAME[&read=1]: dispatcher notices; read=1 marks them read
    async def inbox(req: Request):
        q = query(req)
        return reply(200, ops.store.ops_inbox(q.get("agent", ""), bool(q.get("read"))))

    @router.get("/api/status")
    async def status():
        return reply(200, ops.store.ops_status())

    @router.get("/api/tasks")
    async def tasks():
        return reply(200, ops.store.ops_tasks())

    @router.get("/api/tasks.md")
    async def tasks_md():
        return reply(200, ops.store.ops_board_md(), "text/plain; charset=utf-8")

    @router.post("/api/machines", dependencies=host_routes(server))  # owner action (needs the login like any other Arena write); not a slots.py route
    async def add_machine(req: Request):
        try:
            d = json.loads((await req.body())[:4096] or b"{}")
            out = ops.store.ops_add_machine(d.get("name", ""), d.get("desc", ""), d.get("kind", ""))
        except (ValueError, TypeError, AttributeError) as exc:
            return reply(400, {"error": str(exc)})
        ops.notify()
        return reply(*out)

    @router.get("/ops/slots")
    async def page():
        return reply(200, ops.page(), "text/html; charset=utf-8")

    async def post(req: Request):
        try:
            d = json.loads((await req.body())[:65536] or b"{}")
            out = ops.post(req.url.path, d, req.client.host if req.client else "")
        except (ValueError, TypeError, AttributeError) as exc:
            return reply(400, {"error": str(exc)})
        ops.notify()
        return reply(*out)

    for path in POST_PATHS:
        router.add_api_route(path, post, methods=["POST"])
    router.add_api_route("/api/task/{op}", post, methods=["POST"])
    server.app.include_router(router)
    return ops
