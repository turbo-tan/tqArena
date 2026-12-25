"""One list of everything a person can talk in: Rooms, the Rooms of tasks, and direct messages with agents.

`static/ui/switcher.js` draws it in the sidebar and in the sheet behind the title. A task is a Room with a card and a direct
message is a Room with one agent, so the list says which kind each one is. An agent nobody wrote to yet has no Room: its id is null.
"""
from fastapi import APIRouter


def listed(store, loom):
    cards = {card["id"]: card for card in store.control_list("loom_tasks", 10000)}
    agents = {agent["agent"]: agent for agent in loom.agents() if not agent["revoked"]}
    direct = {row["room"]: row["agent"] for row in store.control_list("loom_dm", 10000)}
    out = []
    for room in store.conversation_rows():
        card, agent = cards.get(room["id"]), direct.get(room["id"])
        item = room | {"kind": "dm" if agent else "task" if card else "room", "active": max(room["last_at"] or 0, room["created"] or 0)}
        if agent:
            if agent not in agents:
                continue
            item |= {"agent": agent, "title": "@" + agent}
        elif card:
            item |= {"title": room["title"] or card.get("title") or "", "state": card["state"], "owner": card.get("owner"),
                     "active": max(item["active"], card.get("updated") or 0)}
        out.append(item)
    known = {item.get("agent") for item in out}
    out += [{"id": None, "kind": "dm", "agent": name, "title": "@" + name, "pinned": False, "participants": [], "last_seq": 0, "news_seq": 0,
             "last_author": None, "last_text": None, "active": 0} for name in agents if name not in known]
    for item in out:
        if item["kind"] == "dm":
            item["status"] = loom.presence.status(agents[item["agent"]])
    return sorted(out, key=lambda item: -item["active"])


def install(server):
    router = APIRouter()

    @router.get("/api/conversations")
    async def conversations():
        return {"conversations": listed(server.get_store(), server.loom)}

    server.app.include_router(router)
