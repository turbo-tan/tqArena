"""Connected agents (Claude Code, Antigravity, ...) as members of a Room, next to its models.

A model answers because the Room starts a turn for it. An agent program answers by itself: a message of the human puts an event in
its inbox, and it posts back with send_message. So the members are kept beside the participants, and no turn logic knows them.
"""
import re

from fastapi import APIRouter, HTTPException

KEY = "loom_room_agents"
NAME = re.compile(r"(?<![\w.-])@([a-z0-9][a-z0-9_-]{0,39})", re.I)


def members(store, rid):
    return (store.control_get(KEY, rid) or {}).get("agents", [])


def named(content):
    return {n.lower() for n in NAME.findall(content or "")}


def called(store, rid, message):
    """The members a message is for: those it names; a message of the human that names nobody (or @all) is for every member.
    An agent's own message only reaches the others by name, so two agents never answer each other in circles."""
    here, names = set(members(store, rid)), named(message.get("content"))
    everybody = message.get("author") == "human" and (not names or "all" in names)
    return (here if everybody else here & names) - {message.get("author")}


def only_agents(store, room, content):
    """No model has to answer: the Room has none that may, or the message names agents and nobody else."""
    here = set(members(store, room["id"]))
    if not here or not isinstance(content, str) or not content.strip() or content.lstrip().startswith("/"):
        return False
    models = {p["slug"] for p in room["participants"] if not p["muted"]}
    names = named(content)
    return not models or bool(names & here) and "all" not in names and not names & models


def join_writers(server, room):
    """The first message of the human in a thread without models: the agents that already write there become its members, so
    the human does not have to add them. A list the human has changed stays as it is."""
    loom, store = getattr(server, "loom", None), server.get_store()
    if loom is None or room["participants"] or store.control_get(KEY, room["id"]) is not None:
        return
    writers = {m["author"] for m in room["messages"] if m.get("kind") == "agent"}
    here = sorted(a["agent"] for a in loom.agents() if a["agent"] in writers and not a["revoked"] and loom.allowed(a, room["id"]))
    if here:
        store.control_put(KEY, room["id"], {"agents": here})


def is_note(server, room, content):
    """Text in the thread of a task that has no models: it is kept as a comment, whether or not an agent is there to read it."""
    loom = getattr(server, "loom", None)
    return bool(loom and not room["participants"] and isinstance(content, str) and content.strip()
                and not content.lstrip().startswith("/") and loom.card(room["id"]))


def install(server, loom, manager):
    router = APIRouter()

    def save(rid, agents):
        server.get_store().control_put(KEY, rid, {"agents": agents})
        manager.emit(rid, {"type": "resync"})
        return manager.room(rid)

    @router.put("/api/rooms/{rid}/agents/{name}")
    async def add(rid: str, name: str):
        room = manager.room(rid)
        agent = next((a for a in loom.agents() if a["agent"] == name and not a["revoked"]), None)
        if agent is None:
            raise HTTPException(404, "No agent with this name")
        if any(p["slug"] == name for p in room["participants"]):
            raise HTTPException(409, f"@{name} is already the name of a model in this Room")
        if not loom.allowed(agent, rid):
            raise HTTPException(403, f"The key of @{name} does not cover this Room")
        here = members(server.get_store(), rid)
        return manager.room(rid) if name in here else save(rid, sorted([*here, name]))

    @router.delete("/api/rooms/{rid}/agents/{name}")
    async def remove(rid: str, name: str):
        manager.room(rid)
        return save(rid, [n for n in members(server.get_store(), rid) if n != name])

    server.app.include_router(router)
