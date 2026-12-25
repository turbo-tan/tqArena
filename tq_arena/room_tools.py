"""The tools of a Room: one choice for all its models, switched with + beside the message box like those of a chat.

The choice is kept where the chats keep theirs (chat_settings.py), under a name that no chat can have. It comes on top of
the tools in the profile of each person. Connected agents (room_agents.py) have their own tools and get none of these.
"""
import asyncio
import time
from dataclasses import dataclass, field

from fastapi import APIRouter, HTTPException, Request

from . import agent_tools, chat_settings, image_gen
from .prompts import assistant_prompt

PREFIX, WINDOW = "room:", "room"
# Not the checklist and the earlier messages: the models of a Room read the whole discussion anyway.
BUILT_IN = ("web_search", "web_extract", "generate_image")
START = ("web_search",)  # on in a new Room
REFUSED_FOR = 600  # seconds; then a server that refused tools is asked again: it may run with other options now
_refused = {}


def chosen(store, rid):
    return chat_settings.read(store, PREFIX + rid)["tools"].get(WINDOW, [])


def save(store, rid, tools):
    store.control_put(chat_settings.NAMESPACE, PREFIX + rid, {"id": PREFIX + rid, "tools": {WINDOW: tools}})


def begin(server, room):
    """A Room that a person has just made. Rooms from before, and the threads of tasks, start with nothing on."""
    save(server.get_store(), room["id"], permitted(server, START))
    return room


def forget(store, rid):
    store.control_delete(chat_settings.NAMESPACE, PREFIX + rid)


def permitted(server, tools):
    manager = getattr(server, "team_manager", None)
    user = manager.current_user() if manager else None
    return [t for t in tools if not user or t in user["tool_ids"]]


def _key(eng, model):
    return eng.get("id"), eng.get("base_url"), model


async def without_tools(server, eng, model):
    """True when the model or its server says that it cannot use tools, or has just refused them."""
    if eng.get("kind") in ("codex", "claude") or time.monotonic() - _refused.get(_key(eng, model), -REFUSED_FOR) < REFUSED_FOR:
        return True
    return (await server._capabilities(eng, model)).get("tools") is False


@dataclass
class Offer:
    """What one person gets for one answer. "room": only because the Room allows it, so it may also be left out."""
    selected: list = field(default_factory=list)
    schemas: list = field(default_factory=list)
    room: bool = False


async def offer(server, rid, eng, profile, turns=()):
    ours = chosen(server.get_store(), rid)
    if not eng or not (ours or profile.get("tools")):
        return Offer()  # without a connection the answer itself says what is missing
    model = profile.get("model") or eng.get("model", "")
    off, local = chat_settings.off_tools(server.load_config()), agent_tools.allowed_engine(eng, model)
    own = [t for t in profile.get("tools", []) if t not in off]
    if any(t in agent_tools.SCHEMAS for t in own) and not local:
        raise ValueError("Agent tools require a local tqserve or the fleet router")
    more = [t for t in permitted(server, ours) if t not in off and t not in own and (local or t not in agent_tools.SCHEMAS)]
    if more and await without_tools(server, eng, model):
        more = []
    selected = own + more
    last = max((i for i, m in enumerate(turns) if m["author"] == "human"), default=0)
    asked = turns[last]["content"] if turns else ""
    answered = next((m["content"] for m in reversed(turns[:last]) if m["author"] != "human"), "")
    schemas = [server.WEB_SEARCH_SCHEMA] if "web_search" in selected else []
    schemas += [v for k, v in agent_tools.SCHEMAS.items() if k in selected and not (k == image_gen.NAME and image_gen.wants_code(asked, answered))]
    servers = {t[4:] for t in selected if t.startswith("mcp:")}
    if servers and getattr(server, "pool", None) is not None:
        schemas += server.pool.schemas(servers)
    return Offer(selected, schemas, bool(more) and not own)


async def offers(server, rid, speakers, context, turns):
    """For several who answer at the same time. Asked before anybody starts, so that a slow model server does not change the order
    of the answers. None: something is wrong with this one, and their own answer says what."""
    profiles, engines = context

    async def one(p):
        profile = profiles[p["profile_id"]]
        return await offer(server, rid, engines[profile["engine"]], profile, turns)
    found = await asyncio.gather(*(one(p) for p in speakers), return_exceptions=True)
    return [x if isinstance(x, Offer) else None for x in found]


async def stream(server, client, eng, body, t0, state, given):
    """The answer of the model. Many servers say only now that they take no tools. When the person did not ask for tools and
    just got those of the Room, the question goes out once more without them, so that a Room never stops for that reason."""
    started = False
    try:
        async for raw in server._stream_once(client, eng, body, t0, state):
            started = True
            yield raw
        return
    except ValueError as exc:
        if started or not given.room or "tools" not in body or body["messages"][-1]["role"] == "tool" or "tool" not in str(exc).lower():
            raise
    del body["tools"]
    head = body["messages"][0]
    body["messages"][0] = head | {"content": head["content"].replace(assistant_prompt(given.schemas), assistant_prompt(), 1)}
    given.selected.clear()
    given.schemas.clear()  # so a call that comes all the same is refused, not run
    async for raw in server._stream_once(client, eng, body, t0, state):
        yield raw
    _refused[_key(eng, body["model"])] = time.monotonic()


async def people(server, room):
    """For the menu: who can use tools at all, and who also those that need a model on the user's own computers."""
    profiles = {p["id"]: p for p in server.load_profiles()}
    engines = {e["id"]: e for e in server.load_config()["engines"]}
    kinds = {}
    for p in room["participants"]:
        profile = profiles.get(p["profile_id"])
        eng = engines.get(profile["engine"]) if profile else None
        if eng:
            kinds[p["slug"]] = eng, profile.get("model") or eng.get("model", "")
    asked = {_key(eng, model): (eng, model) for eng, model in kinds.values()}
    refuses = dict(zip(asked, await asyncio.gather(*(without_tools(server, eng, model) for eng, model in asked.values()))))
    return [{"slug": slug, "tools": not refuses[_key(eng, model)], "local": agent_tools.allowed_engine(eng, model)}
            for slug, (eng, model) in kinds.items()]


def install(server, manager):
    router = APIRouter()

    @router.get("/api/rooms/{rid}/tools")
    async def tools(rid: str):
        found = await people(server, manager.room(rid))  # takes a while: the choice is read afterwards
        return {"people": found, "tools": chosen(server.get_store(), rid)}

    # One switch at a time, so two windows on the same Room never undo each other. Also while somebody is answering: it
    # counts from the next answer.
    @router.patch("/api/rooms/{rid}/tools")
    async def switch(rid: str, request: Request):
        manager.room(rid)
        body = await server.json_object(request)
        tool, on = body.get("tool"), body.get("on")
        cfg, store = server.load_config(), server.get_store()
        if set(body) != {"tool", "on"} or type(on) is not bool or tool not in (*BUILT_IN, *("mcp:" + s["id"] for s in cfg.get("mcp_servers", []))):
            raise HTTPException(422, "Send one tool of a Room, and on or off")
        if on:
            server.team_manager.require_tools([tool])
            chat_settings.refuse_off(cfg, [tool])
        now = [t for t in chosen(store, rid) if t != tool] + ([tool] if on else [])
        save(store, rid, now)
        manager.emit(rid, {"type": "tools", "tools": now})
        return {"tools": now}

    server.app.include_router(router)
