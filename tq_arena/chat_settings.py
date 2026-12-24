"""What one chat may use: its tools in each window and its project folder. And what tqArena offers at all.

A chat keeps its own choices on the server, in the store of the account that owns it. Copies of a chat (continue in a new
chat, export, import, a Room) never carry them. The owner's global switches are in the configuration: "tools_off" lists the
built-in tools that are off, and a tool server is off with its own "enabled".
"""
import re

from fastapi import APIRouter, HTTPException, Request

from . import agent_tools

NAMESPACE = "chat_settings"
FOLDER = "folder"
NAMES = {"web_search": "Web search", "web_extract": "Read web pages", "generate_image": "Pictures", "todo": "Checklist",
         "memory": "Earlier messages", FOLDER: "Project folder"}
MODES = ("off", "readonly", "edit")
MAX_WINDOWS = 64


def off_tools(cfg):
    """Ids of everything the owner has switched off."""
    return [*cfg.get("tools_off", []), *("mcp:" + s["id"] for s in cfg.get("mcp_servers", []) if not s.get("enabled", True))]


def validate_off(value):
    if not isinstance(value, list) or any(not isinstance(t, str) or t not in NAMES for t in value):
        raise ValueError("Unknown tool in tools_off")
    return [t for t in NAMES if t in value]


def refuse_off(cfg, wanted):
    """422 when a chat asks for something that is switched off, whatever the page believes."""
    off = off_tools(cfg)
    tool = next((t for t in wanted if t in off), None)
    if tool:
        name = NAMES.get(tool) or next(s.get("name") or s["id"] for s in cfg["mcp_servers"] if "mcp:" + s["id"] == tool)
        raise HTTPException(422, f"{name} is switched off in tqArena. The owner can switch it on in Add-ins.")


def read(store, sid):
    saved = store.control_get(NAMESPACE, sid) or {}
    return {"tools": saved.get("tools", {}), "workdir": saved.get("workdir", ""), "workspace_mode": saved.get("workspace_mode", "off")}


def check_tools(store, sid, pane, wanted, picture=False):
    """A page that is behind must not use a tool that was switched off in another window.

    A window without a saved choice is one of an API caller, who names the tools with each message. Documents are kept with
    the documents of the chat, and a picture can be asked for in one message.
    """
    kept = read(store, sid)["tools"].get(pane)
    free = {"documents", *(["generate_image"] if picture else [])}
    if kept is not None and any(tool not in kept and tool not in free for tool in wanted):
        raise HTTPException(409, "The tools of this chat were changed in another window. Reload the page.")


def check_folder(store, sid, folder, mode):
    """Only the folder and the mode that are saved with the chat, so no page can take them into another one."""
    saved = read(store, sid)
    if (saved["workspace_mode"], saved["workdir"]) != (mode, str(folder)):
        raise HTTPException(409, "The project folder of this chat was changed, or it is not switched on in this chat. Reload the page.")


def with_folder(req, payload, host):
    """A chat that works in a folder of this computer keeps to the rules of that folder (local_owner.host_routes)."""
    if isinstance(payload, dict) and payload.get("workdir") and str(payload.get("workspace_mode") or "").strip().lower() != "off":
        for guard in host:
            guard.dependency(req)
    return payload


def forget_servers(stores, ids):
    """A tool server that is added later under the same id is another program: no chat of any account has chosen it."""
    gone = {"mcp:" + sid for sid in ids}
    for store in stores() if gone else []:
        for saved in store.control_list(NAMESPACE, 10000):
            tools = {pane: [t for t in chosen if t not in gone] for pane, chosen in saved.get("tools", {}).items()}
            if tools != saved.get("tools", {}):
                store.control_put(NAMESPACE, saved["id"], {**saved, "tools": tools})


def install(server):
    router = APIRouter()

    def valid_id(sid):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", sid):
            raise HTTPException(422, "Invalid chat id")
        return sid

    @router.get("/api/chat-folders")
    async def folders():
        """The project folder of every chat that has one, for the list of chats."""
        if server.team_manager.current_user() or FOLDER in off_tools(server.load_config()):
            return {}
        return {c["id"]: {"workdir": c["workdir"], "workspace_mode": c["workspace_mode"]} for c in server.get_store().control_list(NAMESPACE, 100_000)
                if c.get("workdir") and c.get("workspace_mode", "off") != "off"}

    @router.get("/api/sessions/{sid}/settings")
    async def settings(sid: str):
        return read(server.get_store(), valid_id(sid))

    # A chat without a message has settings too, so a reload keeps them. Only the parts that are sent change.
    @router.put("/api/sessions/{sid}/settings")
    async def save(sid: str, request: Request):
        valid_id(sid)
        body = await server.json_object(request)
        if not body or set(body) - {"tools", "workdir", "workspace_mode"} or ("workdir" in body) != ("workspace_mode" in body):
            raise HTTPException(422, "Send tools, or a folder together with its mode")
        change, cfg = {}, server.load_config()
        if "tools" in body:
            tools = body["tools"]
            if not isinstance(tools, dict) or any(not 0 < len(pane) <= 128 or not isinstance(chosen, list) or any(not isinstance(t, str) for t in chosen)
                                                  for pane, chosen in tools.items()):
                raise HTTPException(422, "Tools are a list for each window")
            known = {"web_search", *agent_tools.SCHEMAS} | {"mcp:" + s["id"] for s in cfg.get("mcp_servers", [])}
            for chosen in tools.values():
                server.team_manager.require_tools(chosen)
            change["tools"] = {pane: [t for t in dict.fromkeys(chosen) if t in known] for pane, chosen in tools.items()}
        if "workdir" in body:
            folder, mode = body["workdir"], body["workspace_mode"]
            if not isinstance(folder, str) or len(folder) > 4096 or mode not in MODES:
                raise HTTPException(422, "Invalid project folder")
            if server.team_manager.current_user():
                raise HTTPException(403, "Project folders need the owner's account")
            if mode != "off":
                with_folder(request, body, server.HOST)
                refuse_off(cfg, [FOLDER])
                try:
                    folder = str(agent_tools.resolve_workspace_dir(folder))
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
            change.update(workdir=folder, workspace_mode=mode)
        store = server.get_store()
        saved = store.control_get(NAMESPACE, sid) or {}
        if "tools" in change:
            change["tools"] = saved.get("tools", {}) | change["tools"]
            if len(change["tools"]) > MAX_WINDOWS:
                raise HTTPException(422, "Too many windows")
        store.control_put(NAMESPACE, sid, {"id": sid, **saved, **change})
        return read(store, sid)

    server.app.include_router(router)
