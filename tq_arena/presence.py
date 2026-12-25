"""Who hears a message: is an agent listening, has it received the last message, is it answering?

An agent program sends no "typing" signal. What the board knows is used instead: an open wait call means listening, an event
that was handed out means received, and a received message without a reply means the agent is working on its answer.

`status` is the one rule for every page: listening, working, away, or never (its key was not used yet). A listener that ends with
the first event (`--once`) is gone while its agent works on the answer: that agent is working, not away.
"""
import re
import time
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException

from .room_agents import called

GAP = 20  # seconds between two wait calls of one listener
ANSWERING = 600  # after this long without a reply it is no longer called "answering"
BUSY = 300  # so long after its last call an agent still counts as working
NAME = re.compile(r"@([a-z0-9][a-z0-9_-]{0,39})")


class Presence:
    def __init__(self, store):
        self.store, self.open, self.left = store, {}, {}
        self.used, self.unanswered = {}, {}  # agent: time of its last call; agent: {room: when it got a message}

    @contextmanager
    def waiting(self, agent):
        """Around a wait call of the agent's listener."""
        self.open[agent] = self.open.get(agent, 0) + 1
        try:
            yield
        finally:
            self.open[agent] -= 1
            self.left[agent] = time.time()

    def listening(self, agent):
        return self.open.get(agent, 0) > 0 or time.time() - self.left.get(agent, 0) < GAP

    def call(self, agent):
        """The agent did something on the board. A wait call does not count: that is only its listener."""
        self.used[agent] = time.time()

    def dealt_with(self, agent, room=None):
        """It has written in this room, or marked its inbox as read."""
        self.unanswered.get(agent, {}).pop(room, None) if room else self.unanswered.pop(agent, None)

    def status(self, agent):
        name, now = agent["agent"], time.time()
        if agent.get("runtime") == "model":
            note = (self.store().control_get("loom_model_status", name) or {}).get("note")
            return "working" if note == "working" else "listening"
        if any(now - at < ANSWERING for at in self.unanswered.get(name, {}).values()):
            return "working"
        if self.listening(name):
            return "listening"
        if now - self.used.get(name, 0) < BUSY:
            return "working"
        return "away" if agent["last_seen"] else "never"

    def last_seen(self, agent):
        """The record is written at most once a minute; this is exact while the server runs."""
        return max(agent["last_seen"] or 0, self.used.get(agent["agent"], 0), self.left.get(agent["agent"], 0)) or None

    def handed_out(self, agent, events):
        """The agent's program has these events now."""
        newest = {e["task_id"]: e["seq"] for e in events if e.get("seq") and e.get("type") in ("mention", "dm", "room")}
        for room, seq in newest.items():
            key = f"{agent}:{room}"
            if seq > (self.store().control_get("loom_received", key) or {}).get("seq", 0):
                self.store().control_put("loom_received", key, {"seq": seq, "at": time.time()})
                self.unanswered.setdefault(agent, {})[room] = time.time()

    def room(self, messages, agents, direct=None, owner=None):
        """State per agent the newest message of the human is for: waiting, answering, received or answered."""
        asked = next((m for m in reversed(messages) if m["author"] == "human" and m.get("content")), None)
        if not asked:
            return []
        names = {direct} if direct else called(self.store(), asked["room"], asked) | set(NAME.findall(asked["content"])) or {owner}
        out = []
        for name in sorted(names & set(agents)):
            row = {k: agents[name][k] for k in ("agent", "status", "last_seen")}
            got = self.store().control_get("loom_received", f"{name}:{asked['room']}") or {}
            if any(m["author"] == name and m["seq"] > asked["seq"] and m.get("content") for m in messages):
                state, at = "answered", None
            elif agents[name]["model"]:
                state, at = "answering" if agents[name]["working"] else "waiting", asked["created"]
            elif got.get("seq", 0) >= asked["seq"]:
                at = got["at"]
                state = "answering" if time.time() - at < ANSWERING else "received"
            else:
                state, at = "waiting", asked["created"]
            out.append(row | {"state": state, "since": at})
        return out


def install(server, loom):
    router = APIRouter()

    def agents():
        found = {}
        for a in loom.agents():
            if not a["revoked"]:
                status = loom.presence.status(a)
                found[a["agent"]] = {"agent": a["agent"], "status": status, "last_seen": loom.presence.last_seen(a),
                                     "model": a["runtime"] == "model", "working": status == "working"}
        return found

    @router.get("/api/loom/presence")
    async def everyone():
        return {"agents": [{k: a[k] for k in ("agent", "status", "last_seen")} for a in agents().values()]}

    @router.get("/api/loom/presence/{rid}")
    async def one_room(rid: str):
        room = server.get_store().room(rid)
        if room is None:
            raise HTTPException(404, "Not found")
        messages = [m | {"room": rid} for m in room["messages"]]
        card = loom.card(rid) or {}
        return {"last_seq": max((m["seq"] for m in messages if m.get("content")), default=0),
                "agents": loom.presence.room(messages, agents(), loom.dm_agent(rid), card.get("owner"))}

    server.app.include_router(router)
