"""Who hears a message: is an agent listening, has it received the last message, is it answering?

An agent program sends no "typing" signal. What the board knows is used instead: an open wait call means listening, an event
that was handed out means received, and a received message without a reply means the agent is working on its answer.
"""
import re
import time
from contextlib import contextmanager

from fastapi import APIRouter, HTTPException

from .room_agents import called

GAP = 20  # seconds between two wait calls of one listener
ANSWERING = 600  # after this long without a reply it is no longer called "answering"
NAME = re.compile(r"@([a-z0-9][a-z0-9_-]{0,39})")


class Presence:
    def __init__(self, store):
        self.store, self.open, self.left = store, {}, {}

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

    def handed_out(self, agent, events):
        """The agent's program has these events now."""
        newest = {e["task_id"]: e["seq"] for e in events if e.get("seq") and e.get("type") in ("mention", "dm", "room")}
        for room, seq in newest.items():
            key = f"{agent}:{room}"
            if seq > (self.store().control_get("loom_received", key) or {}).get("seq", 0):
                self.store().control_put("loom_received", key, {"seq": seq, "at": time.time()})

    def room(self, messages, agents, direct=None, owner=None):
        """State per agent the newest message of the human is for: waiting, answering, received or answered."""
        asked = next((m for m in reversed(messages) if m["author"] == "human" and m.get("content")), None)
        if not asked:
            return []
        names = {direct} if direct else called(self.store(), asked["room"], asked) | set(NAME.findall(asked["content"])) or {owner}
        out = []
        for name in sorted(names & set(agents)):
            row = {"agent": name, "listening": agents[name]["model"] or self.listening(name), "last_seen": agents[name]["last_seen"]}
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
                model = a["runtime"] == "model"
                note = (server.get_store().control_get("loom_model_status", a["agent"]) or {}).get("note") if model else None
                found[a["agent"]] = {"model": model, "working": note == "working", "last_seen": a["last_seen"]}
        return found

    @router.get("/api/loom/presence")
    async def everyone():
        return {"agents": [{"agent": name, "listening": a["model"] or loom.presence.listening(name), "last_seen": a["last_seen"]}
                           for name, a in agents().items()]}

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
