"""Owner-managed Ops bookings and an outbound-only node lease protocol."""
import re
import secrets
import time
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, FiniteFloat
from typing import Literal

from .booking_recurrence import RepeatBooking
from .local_owner import host_routes
from .provider import digest
from .redact import parse_ip
from .team import CURRENT

POLL_PATH = "/node/v1/poll"
NODE_KEY = re.compile(r"tqan_([a-f0-9]{32})\.[a-zA-Z0-9_-]{43}")
JOB_ID = re.compile(r"[a-f0-9]{32}")
RESOURCE = Literal["cpu", "gpu"]
RESULT = Literal["completed", "failed", "stopped"]
SCHEDULABLE = {"queued", "claimed", "planned", "building", "gating"}
NODE_STALE_SECONDS = 65


def booking_activity(store, bookings, task_state, now):
    if not bookings:
        return None
    booking = next((item for item in bookings if item["state"] in {"booked", "running", "lease lost"}), bookings[0])
    node = next((row for row in store.control_list("ops_nodes", 10000)
                 if row["machine"] == booking["machine"] and row["resource"] == booking["resource"]
                 and not row["revoked"] and (not booking["node_id"] or row["id"] == booking["node_id"])), None)
    last_seen = node["last_seen"] if node else None
    state = booking["state"]
    if state == "booked":
        if task_state not in SCHEDULABLE:
            state = "task_paused"
        elif now < booking["starts"]:
            state = "scheduled"
        elif not node:
            state = "needs_node"
        elif not last_seen or now - last_seen > NODE_STALE_SECONDS:
            state = "node_offline"
        else:
            state = "waiting_for_claim"
    elif state == "running":
        state = "leased" if node and task_state in SCHEDULABLE else "stopping"
    elif state == "cancelled" and not booking["result"] and (booking["lease_until"] or 0) > now:
        state = "stopping"
    return {key: booking[key] for key in ("machine", "resource", "starts", "ends", "claim_id")} | {
        "status": state, "node_last_seen": last_seen,
    }


class BookingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    machine: str
    resource: RESOURCE
    starts: FiniteFloat | None = None
    ends: FiniteFloat
    repeat: RepeatBooking | None = None


class EnrollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    machine: str
    resource: RESOURCE


class PollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str | None = None
    result: RESULT | None = None


def install(server, ops):
    if ops is None:
        return
    router, host = APIRouter(), host_routes(server)

    def owner():
        actor = CURRENT.get()
        if not server.vault.configured or not actor or actor.role != "owner":
            raise HTTPException(403, "Sign in as the owner")

    def secure(req):
        if req.url.scheme == "https":
            return
        client = parse_ip(req.client.host if req.client else "")
        if server.TEST_MODE and client and client.is_loopback:
            return
        raise HTTPException(403, "Use HTTPS for node credentials")

    def known_task(rid):
        store = ops.store
        card = server.loom.card(rid)
        return card if card and store.room(rid) is not None else None

    def eligible(rid):
        return (known_task(rid) or {}).get("state") in SCHEDULABLE

    @router.get("/api/ops/bookings")
    def bookings():
        owner()
        return {"bookings": ops.store.ops_bookings(), "machines": [m for m, _ in ops.store.ops_machines()]}

    @router.get("/ops/calendar")
    def calendar_page():
        return FileResponse(server.STATIC / "calendar.html", headers={"Cache-Control": "no-cache"})

    @router.get("/api/ops/calendar")
    def calendar(starts: FiniteFloat, ends: FiniteFloat):
        owner()
        if not (-62135596800 <= starts < ends < 253402300800 and ends - starts <= 32 * 86400):
            raise HTTPException(422, "Choose a calendar window of up to 32 days")
        now = time.time()
        store = ops.store
        bookings, claims = store.ops_calendar(starts, ends, now)
        for booking in bookings:
            if booking["state"] == "cancelled" and not booking["result"] and (booking["lease_until"] or 0) > now:
                booking["state"] = "stopping"
        cards = store.control_list("loom_tasks", 10000)
        titles = {card["id"]: card.get("title") for card in cards}
        return {
            "now": now, "machines": [m for m, _ in store.ops_machines()],
            "tasks": [{"id": card["id"], "title": card.get("title"), "project": card.get("project")}
                      for card in cards if card["state"] in SCHEDULABLE],
            "bookings": [{key: booking[key] for key in ("id", "task_id", "machine", "resource", "starts",
                           "ends", "state", "series_id")} | {"title": titles.get(booking["task_id"])} for booking in bookings],
            "claims": claims,
        }

    @router.post("/api/rooms/{rid}/bookings", status_code=201, dependencies=host)
    async def new_booking(rid: str, payload: BookingRequest):
        owner()
        card = known_task(rid)
        if not card:
            raise HTTPException(404, "Task not found")
        if card["state"] not in SCHEDULABLE:
            raise HTTPException(409, "Book time for a task that is open for work")
        if any(rid in tasks for tasks in server.loom.models.active_tasks.values()):
            raise HTTPException(409, "Stop the task's current worker before booking")
        now = time.time()
        starts = now if payload.starts is None else payload.starts
        if payload.repeat and payload.starts is None:
            raise HTTPException(422, "Choose the first start time for a repeat")
        try:
            later = payload.repeat.later_windows(starts, payload.ends) if payload.repeat else ()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        code, result = ops.store.ops_book(rid, payload.machine, payload.resource, starts, payload.ends, now, later)
        if code != 201:
            raise HTTPException(code, result["detail"])
        return result

    @router.delete("/api/rooms/{rid}/bookings/{bid}")
    async def cancel_booking(rid: str, bid: str, scope: Literal["occurrence", "following"] = "occurrence"):
        owner()
        count = ops.store.ops_cancel_booking(rid, bid, following=scope == "following")
        if not count:
            raise HTTPException(404, "Open booking not found")
        ops.store.ops_grant()
        ops.notify()
        return {"cancelled": bid, "count": count} if scope == "following" else {"cancelled": bid}

    def node_records():
        return ops.store.control_list("ops_nodes", 10000)

    @router.get("/api/ops/nodes")
    def nodes():
        owner()
        return {"nodes": [{key: item[key] for key in ("id", "machine", "resource", "revoked", "last_seen")}
                          for item in node_records()]}

    @router.post("/api/ops/nodes", status_code=201, dependencies=host)
    async def enroll(payload: EnrollRequest, req: Request):
        owner()
        secure(req)
        if payload.machine not in {m for m, _ in ops.store.ops_machines()}:
            raise HTTPException(422, "Choose a registered Ops machine")
        if any(not node["revoked"] and node["machine"] == payload.machine and node["resource"] == payload.resource
               for node in node_records()):
            raise HTTPException(409, "Revoke the current node before enrolling a replacement")
        ident = uuid.uuid4().hex
        key = f"tqan_{ident}.{secrets.token_urlsafe(32)}"
        ops.store.control_put("ops_nodes", ident, {"id": ident, "machine": payload.machine, "resource": payload.resource,
                                                   "key_digest": digest(key), "revoked": False, "last_seen": None})
        return {"id": ident, "key": key}

    @router.delete("/api/ops/nodes/{ident}", dependencies=host)
    async def revoke(ident: str):
        owner()
        if not ops.store.control_update("ops_nodes", ident, revoked=True):
            raise HTTPException(404, "Node not found")
        return {"revoked": ident}

    @router.post(POLL_PATH)
    async def poll(payload: PollRequest, req: Request):
        secure(req)
        key = req.headers.get("authorization", "").removeprefix("Bearer ")
        match = NODE_KEY.fullmatch(key)
        node = ops.store.control_get("ops_nodes", match[1]) if match else None
        if not node or node["revoked"] or not secrets.compare_digest(node["key_digest"], digest(key)):
            raise HTTPException(401, "Invalid or revoked node credential")
        if ((payload.job_id is not None and not JOB_ID.fullmatch(payload.job_id))
                or (payload.result and not payload.job_id)):
            raise HTTPException(422, "A result requires the current booking ID")
        now = time.time()
        if now - (node["last_seen"] or 0) >= 30:
            node = ops.store.control_update("ops_nodes", node["id"], last_seen=now)
            if not node or node["revoked"]:
                raise HTTPException(401, "Invalid or revoked node credential")
        job = ops.store.ops_node_lease(node, payload.job_id, payload.result, eligible, now)
        if payload.result:
            ops.notify()
        return {"job": job}

    server.app.include_router(router)
