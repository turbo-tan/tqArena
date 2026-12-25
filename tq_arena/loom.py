"""Loom phase 1: agent keys, task cards on Rooms, and the agent verbs over REST and MCP.

The verb names and arguments
follow common discussion-board MCP verbs (get_inbox, list_tasks, claim_task, ...) so an agent can point at either one.

- An agent key is an `api_keys` record with the scope "agent" (one revocation path with the provider keys). Agent
  calls are checked by key digest only, so they work while the credential vault is locked; creating or revoking a key
  needs the owner's session.
- Every agent route lives under /agent/ and goes through one bearer check (`principal`). The author of anything an
  agent writes is the key's agent name, never a field of the request.
- A task card is stored per Room in the control namespace "loom_tasks". Agent comments are appended to the Room and
  never start a model turn.
"""

import asyncio
import json
import re
import secrets
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from .provider import digest
from .local_owner import host_routes
from . import memory_providers
from .node_bookings import booking_activity
from .presence import Presence, install as install_presence
from .room_agents import called, install as install_room_agents, members
from .team import CURRENT
from .workspace import project_slug
from . import worker_slots

SCOPE = "agent"
STATES = ("queued", "claimed", "planned", "building", "gating", "review", "done", "blocked", "cancelled")
FLOW = {"queued": "claimed", "claimed": "planned", "planned": "building", "building": "gating", "gating": "review", "review": "done"}
TERMINAL = ("done", "cancelled")
CARD_FIELDS = {"title", "goal", "description", "gate", "owner", "needs", "priority", "branch", "commit", "results", "labels", "plan", "project", "worker_budget"}
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
WORKSPACE = "arena"
MAX_TEXT = 20000
LEASE_DEFAULT, LEASE_MAX = 7200, 7 * 86400  # a lease is renewed by any call of its owner; it lapses after this much silence


class LoomError(Exception):
    def __init__(self, message, status=422):
        super().__init__(message)
        self.status = status


def _text(value, field, limit=MAX_TEXT, required=False):
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        raise LoomError(f"{field} must be text of at most {limit} characters")
    return value


def written_result(card):
    """The work of a task without code. A task with a branch, a coding session or a container for files hands in a commit."""
    code = card.get("branch") or card.get("coding_session") or card.get("worker_budget", {}).get("tier", 1) >= 2
    return "" if code else (card.get("results") or "").strip()


def transition_error(card, new):
    """Why `card` may not move to state `new` (None when it may). Only checkable rules (design App. B)."""
    old = card["state"]
    if new not in STATES:
        return "Unknown state"
    if old in TERMINAL:
        return f"Task is {old}"
    if new in ("blocked", "cancelled") or new == old:
        return None
    if old == "blocked":
        back = card.get("blocked_from", "queued")
        if new != back:
            return f"A blocked task resumes at {back}"
        return None
    if old == "review" and new == "building":
        return None  # rework after review
    if FLOW.get(old) != new:
        return f"{old} -> {new} is not a step of the task template"
    if new == "planned" and not (card.get("plan") or "").strip():
        return "Post a plan before planned"
    if new == "gating" and not (card.get("commit") or "").strip() and not written_result(card):
        return "Record the commit before gating (a task without code: write the result in the field results)"
    if new == "review" and not card.get("gate_report"):
        return "Report the gate before review"
    if new == "done":
        if not card.get("gate_report"):
            return "Report the gate before done"
        if any(not c.get("released") for c in card.get("claims", [])):
            return "Release every machine claim before done"
    return None


def new_card(rid, value, creator):
    card = {"id": rid, "state": "queued", "owner": None, "claims": [], "gate_report": None, "result": None,
            "lease_until": None, "created": time.time(), "updated": time.time(), "created_by": creator, "history": []}
    return apply_fields(card, value)


def apply_fields(card, value):
    if not isinstance(value, dict) or set(value) - CARD_FIELDS:
        raise LoomError("Unknown task field")
    for k in ("title", "goal", "description", "branch", "commit", "results", "plan"):
        if k in value:
            card[k] = _text(value[k], k)
    if "owner" in value:
        if value["owner"] is not None and not (isinstance(value["owner"], str) and NAME.fullmatch(value["owner"])):
            raise LoomError("Owner must be an agent name")
        card["owner"] = value["owner"]
    if "gate" in value:
        g = value["gate"]
        if g is not None and (not isinstance(g, dict) or set(g) - {"check", "target"} or
                              not isinstance(g.get("check", ""), str) or not isinstance(g.get("target", ""), str)):
            raise LoomError("Gate is {check, target}")
        card["gate"] = g
    if "needs" in value:
        n = value["needs"]
        if n is not None and (not isinstance(n, dict) or set(n) - {"resource", "machine", "hours"}):
            raise LoomError("Needs is {resource, machine, hours}")
        card["needs"] = n
    if "project" in value:
        pr = value["project"]
        if pr is not None and (not isinstance(pr, str) or not 1 <= len(pr.strip()) <= 60):
            raise LoomError("Project is a short name (1-60 characters)")
        card["project"] = pr.strip() if pr else None
    if "worker_budget" in value:
        from .loom_runner import WORKER_DEFAULTS, WORKER_LIMITS

        budget = value["worker_budget"]
        if not isinstance(budget, dict) or set(budget) - (WORKER_LIMITS.keys() | {"gpu_machine"}):
            raise LoomError("Worker budget accepts steps, tokens, seconds and tier")
        for key, amount in budget.items():
            if key == "gpu_machine":
                if not isinstance(amount, str) or amount not in worker_slots.machines():
                    raise LoomError("Choose a fleet machine for this worker")
                continue
            minimum = 0 if key == "tier" else 1
            if type(amount) is not int or not minimum <= amount <= WORKER_LIMITS[key]:
                raise LoomError(f"Worker {key} is outside its supported range")
        card["worker_budget"] = WORKER_DEFAULTS | budget
    if "priority" in value:
        if type(value["priority"]) is not int or not 0 <= value["priority"] <= 9:
            raise LoomError("Priority is 0..9")
        card["priority"] = value["priority"]
    if "labels" in value:
        lab = value["labels"]
        if lab is not None and (not isinstance(lab, list) or len(lab) > 20 or any(not isinstance(x, str) or len(x) > 40 for x in lab)):
            raise LoomError("Labels are up to 20 short strings")
        card["labels"] = lab or []
    card.setdefault("title", "")
    card.setdefault("goal", "")
    return card


class Loom:
    def __init__(self, server, rooms):
        self.s = server
        self.rooms = rooms
        self.waiters = {}
        self.presence = Presence(self.store)
        self.lock = asyncio.Lock()
        from .loom_runner import ModelAgents
        self.models = ModelAgents(server, self)

    # keys -----------------------------------------------------------------------------------------------------------
    def store(self):
        return self.s.get_store()

    def create_agent(self, value):
        if not isinstance(value, dict) or set(value) - {"name", "runtime", "rooms", "profile_id"}:
            raise LoomError("Unknown agent setting")
        name = value.get("name")
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise LoomError("Agent name: lower case letters, digits, - and _, up to 40")
        if any(r.get("agent") == name and not r.get("revoked") for r in self.store().control_list("api_keys")):
            raise LoomError("An agent with this name already has a key; revoke it first", 409)
        rooms = value.get("rooms", "*")
        if rooms != "*" and (not isinstance(rooms, list) or len(rooms) > 200 or any(not isinstance(r, str) for r in rooms)):
            raise LoomError('Rooms is "*" or a list of Room ids')
        runtime = _text(value.get("runtime", ""), "runtime", 80) or ""
        profile_id = value.get("profile_id")
        if runtime == "model" or profile_id is not None:
            if not any(p["id"] == profile_id for p in self.s.load_profiles()):
                raise LoomError("Choose one of your model profiles for a local-model agent", 400)
            runtime = "model"
        token = "tqa_" + secrets.token_urlsafe(32)
        record = {"id": uuid.uuid4().hex, "name": "agent " + name, "agent": name, "runtime": runtime, "rooms": rooms,
                  "scopes": [SCOPE], "digest": digest(token), "created": time.time(), "revoked": False, "last_seen": None,
                  **({"profile_id": profile_id} if runtime == "model" else {})}
        self.store().control_put("api_keys", record["digest"], record)
        return public(record) | {"key": token, "connect": connect_lines(token, name)}

    def reconnect(self, kid):
        """A lost key is replaced, never shown again: the old key stops working, the name and scope carry over."""
        row = next((r for r in self.store().control_list("api_keys") if r["id"] == kid and SCOPE in r.get("scopes", [])), None)
        if not row or row.get("revoked"):
            raise LoomError("Agent key not found", 404)
        self.store().control_update("api_keys", row["digest"], revoked=True)
        return self.create_agent({"name": row["agent"], "runtime": row.get("runtime", ""), "rooms": row["rooms"],
                                  **({"profile_id": row["profile_id"]} if row.get("profile_id") else {})})

    def agents(self):
        return [public(r) for r in self.store().control_list("api_keys") if SCOPE in r.get("scopes", [])]

    def principal(self, req):
        token = req.headers.get("authorization", "").removeprefix("Bearer ")
        record = self.store().control_get("api_keys", digest(token)) if 0 < len(token) < 256 else None
        if not record or record.get("revoked") or SCOPE not in record.get("scopes", []):
            raise LoomError("Invalid, revoked or non-agent key", 401)
        if (record.get("last_seen") or 0) < time.time() - 60:
            record = self.store().control_update("api_keys", record["digest"], last_seen=time.time())
            if not record or record.get("revoked"):
                raise LoomError("Invalid, revoked or non-agent key", 401)
        return record

    @staticmethod
    def allowed(agent, rid):
        return agent["rooms"] == "*" or rid in agent["rooms"]

    # tasks ----------------------------------------------------------------------------------------------------------
    def card(self, rid):
        return self.store().control_get("loom_tasks", rid)

    def save(self, card, actor, note=None):
        card["updated"] = time.time()
        if note:
            card["history"] = (card.get("history") or [])[-199:] + [{"t": card["updated"], "by": actor, "note": note}]
        before = self.card(card["id"]) or {}
        self.store().control_put("loom_tasks", card["id"], card)
        self.name_room(card, before.get("title"))
        self.rooms.emit(card["id"], {"type": "task", "task": card})
        return card

    def name_room(self, card, before):
        """The Room of a task has the title of the task, until somebody gives the Room its own name."""
        room = self.store().room(card["id"])
        if room and card.get("title") and (room.get("summary") or "") in ("", before) and room.get("summary") != card["title"]:
            self.store().update_room_summary(card["id"], card["title"])

    def task_for(self, agent, rid):
        if not isinstance(rid, str) or not self.allowed(agent, rid):
            raise LoomError("Task not found", 404)
        card = self.card(rid)
        if not card or self.store().room(rid) is None:
            raise LoomError("Task not found", 404)
        return card

    def create(self, value, actor, room_settings=None):
        rid = self.store().create_room(room_settings or self.default_settings())["id"]
        card = new_card(rid, value, actor)
        self.save(card, actor, "created")
        return card

    def default_settings(self):
        from .agora import settings
        return settings({})

    def with_session(self, card):
        return card | {"coding_session": bool(self.store().control_get("loom_task_changes", card["id"]))}

    def transition_error(self, card, new):
        if why := transition_error(self.with_session(card), new):
            return why
        if (new == "done" and getattr(self.s, "ops", None)
                and (self.store().ops_task_booked(card["id"]) or self.store().ops_task_claim_active(card["id"]))):
            return "Finish or cancel the machine booking and wait for the node to stop before approving"

    def approval_error(self, card, actor):
        """Nobody approves their own written result: there is no commit that somebody else could check later."""
        if card["state"] == "review" and actor == card.get("owner") and not (card.get("commit") or "").strip():
            return "Somebody else approves a task without a commit. It is ready for review, so you are finished"

    def move(self, card, new, actor):
        if new == "done" and (why := self.approval_error(card, actor)):
            raise LoomError(why, 409)
        if why := self.transition_error(card, new):
            raise LoomError(why, 409)
        if new == "blocked" and card["state"] != "blocked":
            card["blocked_from"] = card["state"]
        old, card["state"] = card["state"], new
        card = self.save(card, actor, f"{old} -> {new}")
        if new in TERMINAL:
            self.remember_task(card)
        return card

    def comment(self, rid, author, body, kind="agent"):
        self.presence.dealt_with(author, rid)
        msg = self.store().append_room_message(rid, author, kind, body, mentions=re.findall(r"@([a-z0-9][a-z0-9_-]{0,39})", body))
        self.rooms.emit(rid, {"type": "message", "message": msg})
        return msg

    # memory ---------------------------------------------------------------------------------------------------------
    def memory_settings(self):
        return memory_providers.DEFAULT | (self.store().control_get("settings", "memory") or {})

    def memory(self):
        try:
            return memory_providers.provider(self.store(), self.memory_settings(), self.s.vault)
        except OSError:
            return memory_providers.Builtin(self.store())

    def remember_task(self, card):
        """A finished task is written to the shared task memory in the background; a failure is noted, never raised."""
        gate = card.get("gate_report") or {}
        text = (f"Task '{card.get('title', '')}'" + (f" in project {card['project']}" if card.get("project") else "") +
                f" finished ({card['state']}). Goal: {card.get('goal', '')}. Gate: {gate.get('summary', 'none')}. "
                f"Result: {card.get('result') or ''}. Owner: {card.get('owner') or 'human'}. Commit: {card.get('commit') or 'none'}.")

        async def go():
            try:
                await self.memory().retain("loom-tasks", text, "loom task " + card["id"])
                note = "saved"
            except Exception as exc:  # the provider is outside Arena; keep the task closed either way
                note = "failed: " + str(exc)[:200]
            self.store().control_put("loom_memory_log", card["id"], {"t": time.time(), "note": note})
        try:
            asyncio.get_running_loop().create_task(go())
        except RuntimeError:
            pass

    # direct chats ---------------------------------------------------------------------------------------------------
    def dm_room(self, name, create=False):
        """The one direct-chat Room between the human and an agent (no task card)."""
        rec = self.store().control_get("loom_dm", name)
        if rec and self.store().room(rec["room"]) is not None:
            return rec["room"]
        if not create:
            return None
        rid = self.store().create_room(self.default_settings())["id"]
        self.store().control_put("loom_dm", name, {"room": rid, "agent": name, "created": time.time()})
        self.store().control_put("loom_dm_room", rid, {"agent": name})
        return rid

    def dm_agent(self, rid):
        rec = self.store().control_get("loom_dm_room", rid)
        return rec["agent"] if rec else None

    # inbox ----------------------------------------------------------------------------------------------------------
    def on_event(self, rid, event):
        """Room events -> agent inbox entries: messages that @mention an agent, and messages / state changes on a
        task an agent owns (not its own writes)."""
        card = self.card(rid)
        kind = event.get("type")
        if kind not in ("message", "task"):
            return
        if kind == "message":
            msg = event["message"]
            if msg.get("kind") == "model" and not msg.get("content"):
                return  # a turn being reserved; its finished message follows
            names = set(re.findall(r"@([a-z0-9][a-z0-9_-]{0,39})", msg.get("content") or ""))
            author = msg.get("author")
            body = {"type": "mention", "task_id": rid, "message_id": msg["id"], "seq": msg["seq"], "author": author,
                    "excerpt": (msg.get("content") or "")[:500]}
            targets = {n for n in names if n != author} | called(self.store(), rid, msg)
            if card and card.get("owner") and card["owner"] != author:
                targets.add(card["owner"])
            if members(self.store(), rid):
                body["type"] = "room"
            dm = self.dm_agent(rid)
            if dm and author != dm:
                targets.add(dm)
                body["type"] = "dm"
        else:
            card = event["task"]
            last = (card.get("history") or [{}])[-1]
            body = {"type": "task", "task_id": rid, "state": card["state"], "by": last.get("by"), "note": last.get("note")}
            targets = {card["owner"]} if card.get("owner") and card["owner"] != last.get("by") else set()
        for agent in self.agents():
            if agent["agent"] in targets and not agent["revoked"] and self.allowed(agent, rid):
                self.store().control_event("agent:" + agent["agent"], body | {"title": (card or {}).get("title", ""), "created": time.time()})
                if agent.get("runtime") == "model":
                    self.models.wake(agent["agent"])
                for w in self.waiters.get(agent["agent"], []):
                    if not w.done():
                        w.set_result(True)

    def inbox(self, agent, since_id=None, limit=50, include_read=False):
        owner = "agent:" + agent["agent"]
        cursor = (self.store().control_get("loom_cursor", agent["agent"]) or {}).get("read", 0)
        after = since_id if isinstance(since_id, int) else (0 if include_read else cursor)
        rows = self.store().control_events(owner, after, max(1, min(int(limit or 50), 200)))
        self.presence.handed_out(agent["agent"], rows)
        return {"events": [{"id": r["seq"], **{k: v for k, v in r.items() if k != "seq"}} for r in rows], "read_up_to": cursor}

    # verbs ----------------------------------------------------------------------------------------------------------
    async def call(self, agent, verb, args):
        if not isinstance(args, dict):
            raise LoomError("Arguments must be an object")
        handler = VERBS.get(verb)
        if not handler:
            raise LoomError(f"Unknown verb {verb[:40]!r}. Verbs: " + ", ".join(VERBS), 404)
        ws = args.get("workspace_id", WORKSPACE)
        if not isinstance(ws, str):
            raise LoomError("workspace_id must be text")
        async with self.lock:
            self.renew(agent)
            self.presence.call(agent["agent"])
            out = handler(self, agent, args)
        return await out if asyncio.iscoroutine(out) else out

    def renew(self, agent):
        """Any call by an agent keeps its claims alive; a claim lapses only after LEASE_DEFAULT seconds of silence."""
        now = time.time()
        for c in self.store().control_list("loom_tasks", 10000):
            if c.get("owner") == agent["agent"] and c["state"] not in TERMINAL and (c.get("lease_until") or 0) < now + LEASE_DEFAULT - 60:
                c["lease_until"] = now + LEASE_DEFAULT  # an owner back from silence keeps a task nobody else took
                self.store().control_put("loom_tasks", c["id"], c)


RUNTIMES = {  # label, CLI on PATH, one-click connect on the Arena host
    "claude_code": ("Claude Code", "claude", True), "codex": ("Codex", "codex", False), "antigravity": ("Antigravity", "agy", False), "opencode": ("OpenCode", "opencode", False),
    "hermes": ("Hermes", "hermes", False), "kiro": ("Kiro", "kiro-cli", False), "rest": ("Any program (REST)", None, False),
}


def connect_lines(token, name):
    """Copy-paste lines with the key inside, so the owner never handles a raw key. ARENA_URL is filled in by the page.
    For the apps with hooks the line also sets up the listener, so that messages reach a running session."""
    def hears(app):
        return f" && curl -fsS ARENA_URL/agent/listen.py -o /tmp/tqarena-listen.py && LOOM_KEY={token} python3 /tmp/tqarena-listen.py --url ARENA_URL --setup {app} --name {name}"
    return {
        "claude_code": f'claude mcp add --transport http --scope user loom ARENA_URL/agent/mcp --header "Authorization: Bearer {token}"' + hears("claude_code"),
        "codex": f"echo 'export LOOM_KEY={token}' >> ~/.bashrc && export LOOM_KEY={token} && codex mcp add loom --url ARENA_URL/agent/mcp --bearer-token-env-var LOOM_KEY" + hears("codex"),
        "antigravity": f'agy mcp add --header "Authorization: Bearer {token}" loom ARENA_URL/agent/mcp' + hears("antigravity"),
        "opencode": f'opencode mcp add loom --url ARENA_URL/agent/mcp --header "Authorization=Bearer {token}"',
        "hermes": f"hermes mcp add loom --url ARENA_URL/agent/mcp --auth header   # when asked for the header: Authorization: Bearer {token}",
        "kiro": f"# Kiro has no MCP header option yet: give it this REST call as a tool\ncurl -H 'Authorization: Bearer {token}' -H 'content-type: application/json' -d '{{}}' ARENA_URL/agent/v1/get_inbox",
        "rest": f'curl -H "Authorization: Bearer {token}" -H "content-type: application/json" -d "{{}}" ARENA_URL/agent/v1/get_inbox',
    }


def local_agents():
    import shutil
    return [{"runtime": k, "label": v[0], "installed": bool(v[1] and shutil.which(v[1])) if v[1] else True,
             "one_click": v[2] and bool(v[1] and shutil.which(v[1]))} for k, v in RUNTIMES.items()]


def connect_local(runtime, url, token, name):
    """Run the runtime's own MCP add command on this machine (fixed argv, no shell). Claude Code only for now: the
    others either need an environment variable or ask for the header interactively."""
    import shutil
    import subprocess
    if runtime != "claude_code" or not shutil.which("claude"):
        raise LoomError("One-click connect is available for Claude Code on this machine", 422)
    server = "loom-" + name
    subprocess.run(["claude", "mcp", "remove", "--scope", "user", server], capture_output=True, timeout=30)
    r = subprocess.run(["claude", "mcp", "add", "--transport", "http", "--scope", "user", server, url + "/agent/mcp",
                        "--header", "Authorization: Bearer " + token], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        raise LoomError("claude mcp add failed: " + (r.stderr or r.stdout).replace(token, "***")[:300], 502)
    from .listen import setup
    setup(runtime, url, token, name)
    return server


def public_of(created):
    return {k: v for k, v in created.items() if k not in ("key", "connect")}


def public(record):
    return {k: record.get(k) for k in ("id", "agent", "runtime", "rooms", "created", "revoked", "last_seen", "profile_id")}


def v_get_inbox(loom, agent, a):
    return loom.inbox(agent, a.get("since_id"), a.get("limit", 50), bool(a.get("include_read")))


def v_mark_inbox_read(loom, agent, a):
    up = a.get("up_to_event_id")
    if up is not None and type(up) is not int:
        raise LoomError("up_to_event_id must be an integer")
    if up is None:
        up = 0
        while rows := loom.store().control_events("agent:" + agent["agent"], up, 1000):
            up = rows[-1]["seq"]
    loom.store().control_put("loom_cursor", agent["agent"], {"read": up})
    loom.presence.dealt_with(agent["agent"])
    return {"read_up_to": up}


def v_list_tasks(loom, agent, a):
    status = a.get("status")
    want = {status} if isinstance(status, str) else set(status) if isinstance(status, list) else None
    cards = [c for c in loom.store().control_list("loom_tasks", 10000) if loom.allowed(agent, c["id"])]
    cards = [c for c in cards if want is None or c["state"] in want]
    if a.get("project") is not None:
        cards = [c for c in cards if c.get("project") == a["project"]]
    cards.sort(key=lambda c: (-(c.get("priority") or 0), c["created"]))
    return {"tasks": [summary(c) for c in cards]}


def summary(c):
    return quiet(c) | {k: c.get(k) for k in ("id", "title", "goal", "state", "owner", "priority", "labels", "gate", "branch", "commit", "project",
                                  "results", "lease_until", "updated")}


def quiet(c):
    """An owner whose lease lapsed has gone quiet: the card shows it and any agent may claim the task."""
    return {"quiet": bool(c.get("owner") and c["state"] not in TERMINAL and (c.get("lease_until") or 0) < time.time())}


def assign(card, owner):
    """Assigning a task claims it for that agent (no separate claim step)."""
    card["owner"] = owner
    card["lease_until"] = time.time() + LEASE_DEFAULT if owner else None
    if owner and card["state"] == "queued":
        card["state"] = "claimed"
    if not owner and card["state"] == "claimed":
        card["state"] = "queued"
    return card


def v_get_task(loom, agent, a):
    c = loom.task_for(agent, a.get("task_id"))
    bookings = loom.store().ops_bookings(c["id"]) if getattr(loom.s, "ops", None) else []
    return c | quiet(c) | {"comments": len(loom.store().room(c["id"])["messages"])} | ({"bookings": bookings} if bookings else {})


def v_create_task(loom, agent, a):
    key = _text(a.get("idempotency_key"), "idempotency_key", 200, required=True)
    seen = loom.store().control_get("loom_idem", agent["agent"] + ":" + key)
    if seen:
        return loom.card(seen["task_id"]) or seen
    if agent["rooms"] != "*":
        raise LoomError("This agent key is limited to listed Rooms and cannot create tasks", 403)
    fields = {"title": _text(a.get("title"), "title", 200, required=True), "goal": _text(a.get("goal"), "goal", required=True)}
    for k in ("description", "labels", "project"):
        if a.get(k) is not None:
            fields[k] = a[k]
    owner = a.get("owner")
    if owner is not None and not (isinstance(owner, str) and NAME.fullmatch(owner.lstrip("@"))):
        raise LoomError("owner must be an agent name")
    card = loom.create(fields, agent["agent"])
    if owner:
        card = loom.save(assign(card, owner.lstrip("@")), agent["agent"], "assigned to @" + owner.lstrip("@"))
    loom.store().control_put("loom_idem", agent["agent"] + ":" + key, {"task_id": card["id"]})
    return card


def v_claim_task(loom, agent, a):
    card = loom.task_for(agent, a.get("task_id"))
    lease = a.get("lease_seconds") or LEASE_DEFAULT
    if type(lease) is not int or not 60 <= lease <= LEASE_MAX:
        raise LoomError(f"lease_seconds is 60..{LEASE_MAX}")
    now = time.time()
    held = card.get("owner") and card["owner"] != agent["agent"] and (card.get("lease_until") or 0) > now
    if held:
        raise LoomError(f"Task is claimed by @{card['owner']}", 409)
    if card["state"] in TERMINAL:
        raise LoomError(f"Task is {card['state']}", 409)
    card["owner"], card["lease_until"] = agent["agent"], now + lease
    if card["state"] == "queued":
        card["state"] = "claimed"
    return loom.save(card, agent["agent"], "claimed")


def owned(loom, agent, a):
    card = loom.task_for(agent, a.get("task_id"))
    if card.get("owner") != agent["agent"]:
        raise LoomError("Claim the task first", 409)
    return card


def v_release_task_claim(loom, agent, a):
    card = owned(loom, agent, a)
    card["owner"], card["lease_until"] = None, None
    if card["state"] == "claimed":
        card["state"] = "queued"
    return loom.save(card, agent["agent"], "released")


def v_update_task(loom, agent, a):
    card = owned(loom, agent, a)
    fields = {k: a[k] for k in ("title", "description", "goal", "labels", "gate", "branch", "commit", "results", "plan", "needs", "priority") if k in a and a[k] is not None}
    if "plan" in fields:
        loom.comment(card["id"], agent["agent"], _text(fields["plan"], "plan"), "plan")
    apply_fields(card, fields)
    loom.save(card, agent["agent"], "updated " + ",".join(sorted(fields)) if fields else None)
    status = a.get("status")
    if status is not None and status != card["state"]:
        card = loom.move(card, status, agent["agent"])
    return card


def v_report_gate(loom, agent, a):
    card = owned(loom, agent, a)
    passed = a.get("passed")
    if type(passed) is not bool:
        raise LoomError("passed must be true or false")
    text = _text(a.get("summary"), "summary", required=True)
    numbers = a.get("numbers", {})
    if not isinstance(numbers, dict) or len(json.dumps(numbers)) > 20000:
        raise LoomError("numbers must be a small object")
    msg = loom.comment(card["id"], agent["agent"], ("Gate passed: " if passed else "Gate failed: ") + text, "gate")
    card["gate_report"] = {"passed": passed, "summary": text, "numbers": numbers, "message_id": msg["id"], "t": time.time()}
    return loom.save(card, agent["agent"], "gate " + ("passed" if passed else "failed"))


def v_send_task_for_review(loom, agent, a):
    card = owned(loom, agent, a)
    if card["state"] == "building" and (card.get("commit") or written_result(loom.with_session(card))):
        card = loom.move(card, "gating", agent["agent"])
    return loom.move(card, "review", agent["agent"])


def ops_board(loom):
    ops = getattr(loom.s, "ops", None)
    if ops is None:
        raise LoomError("Machine claims need the Ops board (TQ_ARENA_OPS=1)", 409)
    return ops.store


def sync_claims(loom, card):
    """Mark card claims that the Ops board no longer holds (released by the CLI, the watcher or expiry)."""
    if not any(not c.get("released") for c in card.get("claims", [])) or getattr(loom.s, "ops", None) is None:
        return card
    for c in card["claims"]:
        if not c.get("released"):
            code, st = loom.s.ops.store.ops_claim_status(c["id"])
            if code != 200 or not st["live"]:
                c["released"], c["note"] = time.time(), st.get("note") or st.get("error", "")
    return card


def v_claim_machine(loom, agent, a):
    """Claim a machine slot on the Ops board for an owned task; machine / resource / hours default to the card's needs."""
    card = owned(loom, agent, a)
    board, needs = ops_board(loom), card.get("needs") or {}
    machine, resource, hours = a.get("machine") or needs.get("machine"), a.get("resource") or needs.get("resource") or "gpu", a.get("hours") or needs.get("hours") or 4
    if not isinstance(machine, str) or not machine:
        raise LoomError("Name a machine (or set needs.machine on the card)")
    code, body = board.ops_claim(machine, resource, agent["agent"], f"{card.get('title') or 'task'} [task {card['id']}]", hours)
    if code != 200:
        raise LoomError(json.dumps(body), code)
    card.setdefault("claims", []).append({"id": body["id"], "machine": machine, "resource": resource, "until": body["until"], "released": None})
    loom.save(card, agent["agent"], f"claimed {machine} {resource} (slot #{body['id']})")
    return {"claim": body, "task": card}


def v_release_machine(loom, agent, a):
    card = owned(loom, agent, a)
    cid, note = a.get("claim_id"), _text(a.get("note"), "note", 200, required=True)
    if not any(c["id"] == cid and not c.get("released") for c in card.get("claims", [])):
        raise LoomError("No open machine claim with that id on this task", 404)
    code, body = ops_board(loom).ops_release(cid, agent["agent"], note)
    for c in card["claims"]:
        if c["id"] == cid:
            c["released"], c["note"] = time.time(), note if code == 200 else body.get("error")
    loom.save(card, agent["agent"], f"released slot #{cid}: {note}")
    return {"released": cid, "task": card}


def v_complete_task(loom, agent, a):
    card = sync_claims(loom, owned(loom, agent, a))
    result = _text(a.get("result"), "result", required=True)
    why = loom.transition_error(card, "done") or loom.approval_error(card, agent["agent"])
    if why:
        raise LoomError(why, 409)
    card["result"] = result
    loom.comment(card["id"], agent["agent"], result, "result")
    return loom.move(card, "done", agent["agent"])


def v_cancel_task(loom, agent, a):
    card = loom.task_for(agent, a.get("task_id"))
    if card.get("owner") not in (None, agent["agent"]):
        raise LoomError("Only the task's owner or the human cancels a claimed task", 403)
    reason = _text(a.get("reason"), "reason", required=True)
    loom.comment(card["id"], agent["agent"], "Cancelled: " + reason, "agent")
    return loom.move(card, "cancelled", agent["agent"])


def v_add_task_comment(loom, agent, a):
    card = loom.task_for(agent, a.get("task_id"))
    msg = loom.comment(card["id"], agent["agent"], _text(a.get("body"), "body", required=True))
    return {"id": msg["id"], "seq": msg["seq"], "author": msg["author"]}


def v_list_task_comments(loom, agent, a):
    card = loom.task_for(agent, a.get("task_id"))
    room = loom.store().room(card["id"])
    since = a.get("since_seq", 0)
    return {"comments": [{"id": m["id"], "seq": m["seq"], "author": m["author"], "kind": m["kind"], "body": m["content"],
                          "created": m["created"]} for m in room["messages"] if m["seq"] > (since if type(since) is int else 0)]}


async def v_remember(loom, agent, a):
    """Keep a note in this agent's own memory (its Hindsight bank, or Arena's builtin store)."""
    if a.get("task_id"):
        task = owned(loom, agent, a)
        project = project_slug(task.get("project") or "")
        if not project:
            raise LoomError("The task needs a project")
        try:
            loom.s.workspace.retain_decision(project, _text(a.get("content"), "content", 2000, required=True))
        except ValueError as exc:
            raise LoomError(str(exc)) from exc
        return {"ok": True}
    await loom.memory().retain("agent-" + agent["agent"], _text(a.get("content"), "content", required=True), _text(a.get("context", ""), "context", 500) or "")
    return {"ok": True}


async def v_recall(loom, agent, a):
    """Search memory: scope "tasks" (finished tasks, shared), "mine" (own notes) or "both" (default)."""
    q = _text(a.get("query"), "query", 2000, required=True)
    if a.get("task_id"):
        task = owned(loom, agent, a)
        project = project_slug(task.get("project") or "")
        if not project:
            raise LoomError("The task needs a project")
        return {"provider": "builtin", "results": [
            {"text": note, "from": "project"} for note in await loom.s.workspace.project_notes(project, q)
        ]}
    scope = a.get("scope", "both")
    if scope not in ("tasks", "mine", "both"):
        raise LoomError("scope is tasks, mine or both")
    mem, out = loom.memory(), []
    try:
        if scope in ("tasks", "both"):
            out += [r | {"from": "tasks"} for r in await mem.recall("loom-tasks", q)]
        if scope in ("mine", "both"):
            out += [r | {"from": "mine"} for r in await mem.recall("agent-" + agent["agent"], q)]
    except Exception as exc:
        raise LoomError("Memory provider unavailable: " + str(exc)[:200], 503)
    return {"provider": mem.name, "results": out}


def _chat(loom, agent, room, create=False):
    """The direct chat of this agent with the human, or a Room that has the agent as a member."""
    if room is None:
        return loom.dm_room(agent["agent"], create=create)
    if not isinstance(room, str) or not loom.allowed(agent, room) or (
            room != loom.dm_room(agent["agent"]) and agent["agent"] not in members(loom.store(), room)) or loom.store().room(room) is None:
        raise LoomError("You are not a member of this Room", 404)
    return room


def v_send_message(loom, agent, a):
    """Post in this agent's direct chat with the human (created on first use), or in a Room it is a member of."""
    rid = _chat(loom, agent, a.get("room"), create=True)
    msg = loom.comment(rid, agent["agent"], _text(a.get("body"), "body", required=True))
    return {"id": msg["id"], "seq": msg["seq"], "room": rid}


def v_list_messages(loom, agent, a):
    rid = _chat(loom, agent, a.get("room"))
    if not rid:
        return {"messages": []}
    since = a.get("since_seq", 0)
    return {"room": rid, "messages": [{"id": m["id"], "seq": m["seq"], "author": m["author"], "body": m["content"], "created": m["created"]}
                                      for m in loom.store().room(rid)["messages"] if m["seq"] > (since if type(since) is int else 0)]}


VERBS = {
    "get_inbox": v_get_inbox, "mark_inbox_read": v_mark_inbox_read, "list_tasks": v_list_tasks, "get_task": v_get_task,
    "create_task": v_create_task, "claim_task": v_claim_task, "release_task_claim": v_release_task_claim,
    "update_task": v_update_task, "report_gate": v_report_gate, "send_task_for_review": v_send_task_for_review,
    "complete_task": v_complete_task, "cancel_task": v_cancel_task, "add_task_comment": v_add_task_comment,
    "list_task_comments": v_list_task_comments, "send_message": v_send_message, "list_messages": v_list_messages,
    "remember": v_remember, "recall": v_recall, "claim_machine": v_claim_machine, "release_machine": v_release_machine,
}

S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}
WS = {"workspace_id": S}
TOOLS = [
    ("get_inbox", "Events for this agent: @mentions and changes on tasks it owns.", {**WS, "since_id": I, "limit": I, "include_read": B}, []),
    ("mark_inbox_read", "Mark inbox events read up to an id (all when omitted).", {**WS, "up_to_event_id": I}, []),
    ("list_tasks", "Tasks this agent may see, highest priority first.", {**WS, "status": {}, "project": S}, []),
    ("get_task", "One task card with its history and the number of comments (read them with list_task_comments).", {**WS, "task_id": S}, ["task_id"]),
    ("create_task", "Create a task (a new Room with a task card); owner assigns and claims it for that agent.", {**WS, "title": S, "goal": S, "idempotency_key": S, "owner": S, "project": S, "description": S, "labels": {"type": "array", "items": S}}, ["title", "goal", "idempotency_key"]),
    ("claim_task", "Claim an unassigned or quiet task; the claim stays while this agent keeps working.", {**WS, "task_id": S, "lease_seconds": I}, ["task_id"]),
    ("release_task_claim", "Give a claimed task back.", {**WS, "task_id": S}, ["task_id"]),
    ("update_task", "Edit an owned task's fields (plan, commit, gate, branch, results...) and optionally its status.",
     {**WS, "task_id": S, "title": S, "description": S, "goal": S, "status": S, "plan": S, "commit": S, "branch": S, "results": S,
      "labels": {"type": "array", "items": S}, "gate": {"type": "object"}, "needs": {"type": "object"}, "priority": I}, ["task_id"]),
    ("report_gate", "Report the gate result of an owned task (posted to its Room).", {**WS, "task_id": S, "passed": B, "summary": S, "numbers": {"type": "object"}}, ["task_id", "passed", "summary"]),
    ("send_task_for_review", "Move an owned task to review (needs a gate report, and a commit or, for a task without code, the field results).", {**WS, "task_id": S}, ["task_id"]),
    ("complete_task", "Finish an owned task after its review (needs a gate report and released machine claims). Without a commit somebody else approves it.", {**WS, "task_id": S, "result": S}, ["task_id", "result"]),
    ("cancel_task", "Cancel a task with a reason.", {**WS, "task_id": S, "reason": S}, ["task_id", "reason"]),
    ("add_task_comment", "Post a comment in the task's Room (no model turn starts).", {**WS, "task_id": S, "body": S}, ["task_id", "body"]),
    ("list_task_comments", "The task Room's messages.", {**WS, "task_id": S, "since_seq": I}, ["task_id"]),
    ("send_message", "Reply in your direct chat with the human, or in a Room you are a member of (room: the task_id of the event).", {**WS, "body": S, "room": S}, ["body"]),
    ("remember", "Keep a note in your own memory or in the project of an owned task.", {**WS, "content": S, "context": S, "task_id": S}, ["content"]),
    ("recall", "Search memory, or search only the project of an owned task.", {**WS, "task_id": S, "query": S, "scope": {"type": "string", "enum": ["tasks", "mine", "both"]}}, ["query"]),
    ("list_messages", "Messages of your direct chat with the human, or of a Room you are a member of.", {**WS, "since_seq": I, "room": S}, []),
    ("claim_machine", "Claim a machine slot (Ops board) for an owned task; defaults come from the card's needs.",
     {**WS, "task_id": S, "machine": S, "resource": {"type": "string", "enum": ["gpu", "cpu"]}, "hours": {"type": "number"}}, ["task_id"]),
    ("release_machine", "Release a machine slot of an owned task with the measured result.", {**WS, "task_id": S, "claim_id": I, "note": S},
     ["task_id", "claim_id", "note"]),
]
assert {t[0] for t in TOOLS} == set(VERBS)
MCP_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


def install(server, rooms):
    loom = Loom(server, rooms)
    router, host = APIRouter(), host_routes(server)

    def fail(exc):
        return JSONResponse({"error": {"message": str(exc)}}, status_code=exc.status)

    # owner side (behind the Arena session like every /api route)
    @router.get("/api/loom/agents")
    async def agents():
        return {"agents": loom.agents()}

    @router.post("/api/loom/agents", status_code=201, dependencies=host)
    async def new_agent(req: Request):
        try:
            return loom.create_agent(await req.json())
        except LoomError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, "Body must be JSON") from exc

    @router.delete("/api/loom/agents/{kid}", dependencies=host)
    async def revoke(kid: str):
        row = next((r for r in server.get_store().control_list("api_keys") if r["id"] == kid and SCOPE in r.get("scopes", [])), None)
        if not row:
            raise HTTPException(404, "Agent key not found")
        loom.models.stop(row["agent"])
        server.get_store().control_update("api_keys", row["digest"], revoked=True)
        return {"ok": True}

    @router.post("/api/loom/models/{name}/stop", dependencies=host)
    async def stop_model(name: str):
        return {"stopped": loom.models.stop(name)}

    @router.get("/api/loom/models")
    async def models():
        """Model profiles that can be agents, and what each model agent is doing."""
        status = {r["agent"]: r for r in [dict(v, agent=k) for k, v in ((a["agent"], server.get_store().control_get("loom_model_status", a["agent"]) or {}) for a in loom.agents())]}
        return {"profiles": [{"id": p["id"], "name": p.get("name") or p["id"], "engine": p.get("engine"), "model": p.get("model")} for p in server.load_profiles()],
                "status": {k: v for k, v in status.items() if v.get("note")},
                "reservation_machines": sorted(worker_slots.machines()) if worker_slots.enabled() else []}

    @router.get("/api/loom/local-agents")
    async def local():
        return {"agents": local_agents()}

    @router.post("/api/loom/local-agents/connect", status_code=201, dependencies=host)
    async def local_connect(req: Request):
        """One click: create (or replace) an agent key and register it in this machine's Claude Code, user scope.
        The key goes straight into Claude Code's config and is never shown."""
        try:
            value = await req.json()
            runtime = value.get("runtime", "claude_code")
            name = value.get("name") or ("claude-" + __import__("socket").gethostname().split(".")[0].lower())
            name = re.sub(r"[^a-z0-9_-]", "-", name.lower())[:40].strip("-")
            old = next((r for r in server.get_store().control_list("api_keys") if r.get("agent") == name and not r.get("revoked") and SCOPE in r.get("scopes", [])), None)
            res = loom.reconnect(old["id"]) if old else loom.create_agent({"name": name, "runtime": RUNTIMES.get(runtime, ("",))[0]})
            port = getattr(server.app.state, "port", None) or req.url.port or 7860
            mcp_name = await asyncio.to_thread(connect_local, runtime, f"http://127.0.0.1:{port}", res["key"], name)
            return public_of(res) | {"connected": mcp_name, "hint": f"Start a new Claude Code session: its tools now include {mcp_name} (get_inbox, list_tasks, ...)."}
        except LoomError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except (ValueError, AttributeError) as exc:
            raise HTTPException(422, "Body must be a JSON object") from exc

    @router.post("/api/loom/agents/{kid}/reconnect", status_code=201, dependencies=host)
    async def reconnect(kid: str):
        try:
            return loom.reconnect(kid)
        except LoomError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @router.post("/api/rooms/{rid}/comment", status_code=201)
    async def human_comment(rid: str, req: Request):
        """The human writes in a task or agent-chat Room without starting a model turn."""
        if server.get_store().room(rid) is None:
            raise HTTPException(404, "Room not found")
        try:
            value = await req.json()
            body = _text(value.get("content") if isinstance(value, dict) else None, "content", 100000, required=True)
        except (LoomError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        return loom.comment(rid, "human", body, "human")

    @router.get("/api/loom/chats")
    async def chats():
        out = []
        for a in loom.agents():
            if a["revoked"]:
                continue
            rid = loom.dm_room(a["agent"])
            last = None
            if rid:
                msgs = server.get_store().room(rid)["messages"]
                last = msgs[-1] if msgs else None
            out.append({"agent": a["agent"], "room": rid, "last_seen": a["last_seen"],
                        "last": {k: last[k] for k in ("author", "content", "created")} if last else None})
        return {"chats": out}

    @router.post("/api/loom/chats/{name}", status_code=201)
    async def open_chat(name: str):
        if not any(a["agent"] == name and not a["revoked"] for a in loom.agents()):
            raise HTTPException(404, "No agent with this name")
        return {"room": loom.dm_room(name, create=True)}

    @router.get("/api/loom/tasks")
    async def tasks(project: str | None = None):
        cards = server.get_store().control_list("loom_tasks", 10000)
        if project is not None:
            cards = [c for c in cards if (c.get("project") or "") == project]
        return {"tasks": [summary(c) for c in cards]}

    @router.get("/api/loom/projects")
    async def projects():
        counts = {}
        for c in server.get_store().control_list("loom_tasks", 10000):
            p = counts.setdefault(c.get("project") or "", {"name": c.get("project") or "", "open": 0, "done": 0, "needs_you": 0})
            p["done" if c["state"] in TERMINAL else "open"] += 1
            p["needs_you"] += c["state"] in ("review", "blocked")
        return {"projects": sorted(counts.values(), key=lambda p: (-p["needs_you"], -p["open"], p["name"])), "machines": server.ops is not None}

    @router.get("/api/loom/memory")
    async def memory_get():
        s = loom.memory_settings()
        mem = loom.memory()
        ok = None
        if isinstance(mem, memory_providers.Hindsight):
            try:
                ok = await mem.health()
            except Exception:
                ok = False
        configured = bool(s.pop("key_ciphertext", None))
        return s | {"active": mem.name, "healthy": ok, "vault_key_configured": configured}

    @router.get("/api/loom/memory/search")
    async def memory_search(q: str = ""):
        if not q.strip() or len(q) > 2000:
            raise HTTPException(422, "Search text is required (up to 2000 characters)")
        mem = loom.memory()
        try:
            return {"provider": mem.name, "results": await mem.recall("loom-tasks", q.strip(), 10)}
        except Exception as exc:
            raise HTTPException(503, "Memory provider unavailable: " + str(exc)[:200]) from exc

    @router.put("/api/loom/memory", dependencies=host)
    async def memory_put(req: Request):
        try:
            payload = await req.json()
            if not isinstance(payload, dict):
                raise ValueError("Memory settings must be an object")
            key = payload.pop("vault_key", None)
            previous = loom.memory_settings()
            value = memory_providers.validate(payload)
            if value["embedding_engine_id"]:
                server.workspace.project_embedding(value["embedding_engine_id"], value["embedding_model"])
            if key is not None:
                if not isinstance(key, str) or len(key) > 4096:
                    raise ValueError("Invalid Hindsight key")
                if key:
                    value["key_ciphertext"] = server.vault.encrypt_record({"key": key})
            elif previous.get("key_ciphertext") and previous["url"] == value["url"]:
                value["key_ciphertext"] = previous["key_ciphertext"]
        except (ValueError, PermissionError) as exc:
            raise HTTPException(422, str(exc)) from exc
        server.get_store().control_put("settings", "memory", value)
        return await memory_get()

    @router.get("/api/rooms/{rid}/task")
    async def get_task(rid: str):
        card = loom.card(rid)
        if not card or server.get_store().room(rid) is None:
            raise HTTPException(404, "This Room has no task card")
        usage = loom.store().control_get("loom_worker_usage", rid)
        now = time.time()
        bookings = loom.store().ops_bookings(rid, now) if getattr(server, "ops", None) else []
        can_book = bool(getattr(server, "ops", None) and server.vault.configured)
        booking_data = {"can_book": can_book, "bookings": bookings,
                        "booking_activity": booking_activity(loom.store(), bookings, card["state"], now)} if can_book or bookings else {}
        return card | {"worker_usage": usage or {}, "worker": loom.models.task_status(card)} | booking_data

    def changes_task(rid):
        actor = CURRENT.get()
        if not server.vault.configured or not actor or actor.role != "owner":
            raise HTTPException(403, "Sign in as the owner to review task changes")
        card = loom.card(rid)
        if not card or loom.store().room(rid) is None:
            raise HTTPException(404, "This Room has no task card")
        return card

    @router.get("/api/rooms/{rid}/task/changes")
    async def get_task_changes(rid: str):
        card = changes_task(rid)
        link = loom.store().control_get("loom_task_changes", rid) or {}
        session = loom.store().control_get("attached_sessions", link["session_id"]) if link else None
        return {"commit": card.get("commit"), "gate_report": card.get("gate_report"), "session_id": link.get("session_id"),
                "session_title": session["title"] if session else None, "connected": bool(session and session["connected"]),
                "updated": session["updated"] if session else None, "changes": session.get("changes") if session else None}

    @router.put("/api/rooms/{rid}/task/changes")
    async def link_task_changes(rid: str, payload: dict):
        changes_task(rid)
        session_id = payload.get("session_id")
        if set(payload) != {"session_id"} or (session_id is not None and
                (not isinstance(session_id, str) or not re.fullmatch(r"[a-f0-9]{64}", session_id))):
            raise HTTPException(422, "Choose an attached OpenCode session")
        if session_id is None:
            loom.store().control_delete("loom_task_changes", rid)
        else:
            server.connectors_manager.session(session_id)
            loom.store().control_put("loom_task_changes", rid, {"session_id": session_id})
        return await get_task_changes(rid)

    @router.post("/api/rooms/{rid}/task/retry", status_code=202, dependencies=host)
    async def retry_task(rid: str):
        async with loom.lock:
            card = loom.card(rid)
            if not card or server.get_store().room(rid) is None:
                raise HTTPException(404, "This Room has no task card")
            worker = loom.models.task_status(card)
            if not worker or not worker["can_retry"]:
                raise HTTPException(409, "Retry requires an idle model worker, an active task, and remaining budget.")
            loom.save(card, "human", "worker retry requested")
            return {"queued": True}

    @router.post("/api/rooms/{rid}/task/dispatch", dependencies=host)
    async def dispatch_task(rid: str):
        from .agent_tools import allowed_engine
        from .worker_slots import validate_endpoint
        async with loom.lock:
            card = loom.card(rid)
            if not card or server.get_store().room(rid) is None:
                raise HTTPException(404, "This Room has no task card")
            if card.get("owner") or card["state"] != "queued":
                raise HTTPException(409, "Queue an unassigned task before dispatching")
            if getattr(server, "ops", None) and loom.store().ops_task_booked(rid):
                raise HTTPException(409, "This task is scheduled on a booked node")
            busy = {c["owner"] for c in loom.store().control_list("loom_tasks", 10000)
                    if c.get("owner") and c["state"] not in TERMINAL}
            profiles = {p["id"]: p for p in server.load_profiles()}
            engines = {e["id"]: e for e in server.load_config()["engines"]}
            machine = card.get("worker_budget", {}).get("gpu_machine")
            candidates = []
            for agent in loom.store().control_list("api_keys"):
                if not loom.models.is_model(agent) or not loom.allowed(agent, rid):
                    continue
                name = agent["agent"]
                running = loom.models.running.get(name)
                if name in busy or (running and not running.done()):
                    continue
                profile = profiles.get(agent["profile_id"], {})
                engine = engines.get(profile.get("engine"))
                if not engine or not allowed_engine(engine, profile.get("model") or engine.get("model")):
                    continue
                if machine:
                    try:
                        validate_endpoint(engine, machine)
                    except ValueError:
                        continue
                candidates.append(agent)
            if not candidates:
                raise HTTPException(409, "No idle Local model agent can take this task. Add one under Agents, or wait for a busy one.")
            chosen = min(candidates, key=lambda agent: (agent.get("last_seen") or 0, agent["agent"]))
            return loom.save(assign(card, chosen["agent"]), "human", "dispatched to @" + chosen["agent"])

    @router.post("/api/rooms/{rid}/task/stop")
    async def stop_task(rid: str):
        if not loom.card(rid) or server.get_store().room(rid) is None:
            raise HTTPException(404, "This Room has no task card")
        return {"stopped": loom.models.stop_task(rid)}

    @router.put("/api/rooms/{rid}/task")
    async def put_task(rid: str, req: Request):
        """The human creates or edits a Room's task card; `state` moves it under the same rules agents follow."""
        if server.get_store().room(rid) is None:
            raise HTTPException(404, "Room not found")
        try:
            value = await req.json()
            if not isinstance(value, dict):
                raise LoomError("Task must be an object")
            if isinstance(value.get("worker_budget"), dict) and value["worker_budget"].get("tier") in (2, 3):  # files and commands in a container
                host[0].dependency(req)
            state = value.pop("state", None)
            async with loom.lock:
                card = loom.card(rid)
                if card is None:
                    card = new_card(rid, value, "human")
                    loom.save(card, "human", "created")
                elif value:
                    owner = value.pop("owner", card.get("owner"))
                    apply_fields(card, value)
                    if owner != card.get("owner"):
                        assign(card, owner.lstrip("@") if owner else None)
                    loom.save(card, "human", "updated " + ",".join(sorted(value) + (["owner"] if owner != card.get("owner") else [])))
                if card.get("owner") and card["state"] == "queued":
                    card = loom.save(assign(card, card["owner"]), "human", "assigned to @" + card["owner"])
                if state is not None and state != card["state"]:
                    card = loom.move(card, state, "human")
            return card
        except LoomError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, "Body must be JSON") from exc

    # agent side: every route below authenticates with the agent key first
    @router.post("/agent/v1/{verb}")
    async def rest(verb: str, req: Request):
        try:
            agent = loom.principal(req)
            try:
                args = await req.json()
            except ValueError:
                raise LoomError("Body must be JSON")
            return await loom.call(agent, verb, args)
        except LoomError as exc:
            return fail(exc)

    @router.get("/agent/v1")
    async def verbs(req: Request):
        """What an agent without MCP can call: every verb with its arguments."""
        try:
            loom.principal(req)
        except LoomError as exc:
            return fail(exc)
        return {"call": "POST /agent/v1/<verb> with a JSON object",
                "verbs": [{"verb": n, "does": d, "arguments": [k for k in p if k != "workspace_id"], "required": r} for n, d, p, r in TOOLS]}

    @router.get("/agent/listen.py")
    async def listener():
        """The listener, one file without other packages, for a computer without tqArena. It holds no secret."""
        return FileResponse(Path(__file__).with_name("listen.py"), media_type="text/x-python")

    @router.get("/agent/v1/wait")
    async def wait(req: Request, since_id: int = 0, timeout: int = 25):
        """Long poll: returns when the inbox has events after since_id, or after timeout seconds (zero model tokens
        while idle)."""
        try:
            agent = loom.principal(req)
        except LoomError as exc:
            return fail(exc)
        timeout = max(1, min(timeout, 60))
        with loom.presence.waiting(agent["agent"]):
            rows = loom.inbox(agent, since_id, 50)["events"]
            if not rows:
                fut = asyncio.get_running_loop().create_future()
                loom.waiters.setdefault(agent["agent"], []).append(fut)
                try:
                    await asyncio.wait_for(fut, timeout)
                except asyncio.TimeoutError:
                    pass
                finally:
                    loom.waiters[agent["agent"]].remove(fut)
                rows = loom.inbox(agent, since_id, 50)["events"]
        return {"events": rows}

    @router.get("/agent/mcp")
    async def mcp_get():
        return Response(status_code=405, headers={"Allow": "POST"})

    @router.post("/agent/mcp")
    async def mcp(req: Request):
        try:
            agent = loom.principal(req)
        except LoomError as exc:
            return fail(exc)
        try:
            msg = await req.json()
        except ValueError:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, 400)
        if isinstance(msg, list):
            out = [r for r in [await mcp_one(agent, m) for m in msg] if r is not None]
            return JSONResponse(out) if out else Response(status_code=202)
        out = await mcp_one(agent, msg)
        return JSONResponse(out) if out is not None else Response(status_code=202)

    async def mcp_one(agent, m):
        if not isinstance(m, dict) or m.get("jsonrpc") != "2.0" or not isinstance(m.get("method"), str):
            return {"jsonrpc": "2.0", "id": m.get("id") if isinstance(m, dict) else None, "error": {"code": -32600, "message": "Invalid request"}}
        mid, method, params = m.get("id"), m["method"], m.get("params") or {}
        if "id" not in m:
            return None  # notification
        if method == "initialize":
            asked = params.get("protocolVersion")
            return ok(mid, {"protocolVersion": asked if asked in MCP_VERSIONS else MCP_VERSIONS[0],
                            "capabilities": {"tools": {"listChanged": False}},
                            "serverInfo": {"name": "tqArena Loom", "version": "1"},
                            "instructions": f"You are @{agent['agent']}. Tasks are Rooms; comments never start a model turn."})
        if method == "ping":
            return ok(mid, {})
        if method == "tools/list":
            return ok(mid, {"tools": [{"name": n, "description": d, "inputSchema": {"type": "object", "properties": p, "required": r}}
                                      for n, d, p, r in TOOLS]})
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            try:
                value = await loom.call(agent, name, args)
                return ok(mid, {"content": [{"type": "text", "text": json.dumps(value)}], "structuredContent": value, "isError": False})
            except LoomError as exc:
                return ok(mid, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}

    def ok(mid, result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    server.app.include_router(router)
    install_presence(server, loom)
    install_room_agents(server, loom, rooms)
    return loom
