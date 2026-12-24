"""Outbound client attachment. Commands run in the client, never on Arena."""

import asyncio
from difflib import unified_diff
import hashlib
import json
import time
import uuid

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from .provider import ProviderError
from .local_owner import host_routes
from .team import CURRENT


def review_changes(files):
    if not isinstance(files, list) or len(files) > 16:
        raise ValueError("Invalid change snapshot")
    changes = []
    remaining = 96_000
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError("Invalid file change")
        path, before, after = (entry.get(key) for key in ("file", "before", "after"))
        if (not isinstance(path, str) or not 1 <= len(path) <= 500 or any(ord(c) < 32 for c in path)
                or not isinstance(before, str) or not isinstance(after, str)):
            raise ValueError("Invalid file change")
        size = len(before.encode()) + len(after.encode())
        if size > 24_000 or size > remaining:
            continue
        remaining -= size
        patch = "\n".join(unified_diff(before.splitlines(), after.splitlines(), "a/" + path, "b/" + path, lineterm=""))
        if patch:
            changes.append({"path": path, "patch": patch})
    return changes


class Connectors:
    def __init__(self, server):
        self.s = server
        self.connections = {}

    def recover(self):
        for row in self.s.get_store().control_list("attached_sessions", 10000):
            row["connected"] = False
            self.s.get_store().control_put("attached_sessions", row["id"], row)
        for row in self.s.get_store().control_list("client_commands", 10000):
            if row["status"] in ("sent", "queued"):
                row["status"] = (
                    "unconfirmed" if row["status"] == "sent" else "cancelled"
                )
                self.s.get_store().control_put("client_commands", row["id"], row)

    def session(self, sid):
        row = self.s.get_store().control_get("attached_sessions", sid)
        if not row:
            raise HTTPException(404, "Session not found")
        return row

    async def dispatch(self, row, command):
        ws = self.connections.get(row["connector"])
        if not ws or not row["connected"]:
            raise HTTPException(409, "Client is disconnected")
        # Persist before sending; a missing ACK is uncertain, never automatically retried.
        command["status"] = "sent"
        self.s.get_store().control_put("client_commands", command["id"], command)
        try:
            await ws.send_json(
                {
                    "type": "command",
                    "id": command["id"],
                    "session_id": row["native_id"],
                    "action": command["action"],
                    "text": command.get("text", ""),
                }
            )
        except Exception:
            command["status"] = "unconfirmed"
            self.s.get_store().control_put("client_commands", command["id"], command)
            raise HTTPException(
                409, "Delivery is unconfirmed; inspect the client before retrying"
            )

    async def command(self, sid, action, text=""):
        self.s.provider_manager.ready()
        row = self.session(sid)
        if not row["connected"] or row["connector"] not in self.connections:
            raise HTTPException(409, "Client is disconnected")
        if (
            action not in ("send", "stop")
            or not isinstance(text, str)
            or action == "send"
            and not 1 <= len(text.strip()) <= 20000
        ):
            raise HTTPException(422, "Expected send text or stop")
        pending = [
            r
            for r in self.s.get_store().control_list("client_commands")
            if r["session"] == sid and r["status"] in ("queued", "sent")
        ]
        if action == "send" and any(r["action"] == "send" for r in pending):
            raise HTTPException(
                409, "A follow-up is already queued or awaiting acknowledgement"
            )
        if action == "stop":
            for old in pending:
                if old["status"] == "queued":
                    old["status"] = "cancelled"
                    self.s.get_store().control_put("client_commands", old["id"], old)
            # Cancel attached provider work too. Approval dialogs remain client-owned.
            for request in self.s.get_store().control_list("provider_requests", 100):
                ref = request.get("client", {})
                if (
                    ref.get("instance") == row["instance"]
                    and ref.get("session") == row["native_id"]
                    and self.s.provider_manager.owners.get(request["id"])
                    == row["owner"]
                ):
                    task = self.s.provider_manager.active.get(request["id"])
                    if task:
                        task.cancel()
        cmd = {
            "id": uuid.uuid4().hex,
            "session": sid,
            "owner": row["owner"],
            "action": action,
            "text": text,
            "status": "queued",
            "created": time.time(),
        }
        self.s.get_store().control_put("client_commands", cmd["id"], cmd)
        if action == "stop" or row["status"] == "idle":
            if action == "send":
                row["status"] = "busy"
                self.s.get_store().control_put("attached_sessions", sid, row)
            await self.dispatch(row, cmd)
        return cmd

    async def socket(self, ws: WebSocket):
        origin = ws.headers.get("origin")
        expected = (
            ("https" if ws.url.scheme == "wss" else "http")
            + "://"
            + ws.headers.get("host", "")
        )
        if origin and origin != expected:
            await ws.close(code=4403)
            return
        await ws.accept()
        connector = None
        watcher = None
        try:
            async with asyncio.timeout(5):
                raw = await ws.receive_text()
                if len(raw) > 4096:
                    raise ValueError("Connector hello too large")
                hello = json.loads(raw)
                if not isinstance(hello, dict):
                    raise ValueError("Invalid connector hello")
            principal = self.s.provider_manager.principal(
                hello.get("key", ""), "connector"
            )
            instance = hello.get("instance")
            if (
                hello.get("type") != "hello"
                or not isinstance(instance, str)
                or not 1 <= len(instance) <= 160
                or hello.get("client") != "opencode"
            ):
                raise ValueError("Invalid connector hello")
            connector = hashlib.sha256(
                (principal["id"] + ":" + instance).encode()
            ).hexdigest()
            if connector in self.connections:
                await ws.close(code=4409)
                return
            self.connections[connector] = ws
            await ws.send_json({"type": "welcome", "connector_id": connector})

            async def expire():
                while True:
                    await asyncio.sleep(1)
                    try:
                        self.s.provider_manager.principal(hello["key"], "connector")
                    except ProviderError:
                        await ws.close(code=4401)
                        return

            watcher = asyncio.create_task(expire())
            while True:
                raw = await ws.receive_text()
                if len(raw) > 1024 * 1024:
                    raise ValueError("Connector frame too large")
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError("Invalid connector frame")
                if data.get("type") == "ping":
                    await ws.send_json({"type": "pong"})
                    continue
                if data.get("type") == "ack":
                    cmd = self.s.get_store().control_get(
                        "client_commands", data.get("id", "")
                    )
                    if (
                        not cmd
                        or cmd["owner"] != principal["id"]
                        or self.session(cmd["session"])["connector"] != connector
                        or cmd["status"] != "sent"
                    ):
                        raise ValueError("Unknown command acknowledgement")
                    cmd["status"] = (
                        "acknowledged" if data.get("ok") is True else "failed"
                    )
                    cmd["detail"] = str(data.get("detail", ""))[:300]
                    self.s.get_store().control_put("client_commands", cmd["id"], cmd)
                    self.s.get_store().control_event(
                        cmd["session"], {"type": "command", "command": cmd}
                    )
                    continue
                if (
                    data.get("type") != "snapshot"
                    or not isinstance(data.get("sessions"), list)
                    or len(data["sessions"]) > 200
                ):
                    raise ValueError("Expected bounded session snapshot")
                seen = set()
                for item in data["sessions"]:
                    native = item.get("id")
                    if (
                        not isinstance(native, str)
                        or not 1 <= len(native) <= 160
                        or native in seen
                    ):
                        raise ValueError("Invalid session ID")
                    seen.add(native)
                    sid = hashlib.sha256(
                        (connector + ":" + native).encode()
                    ).hexdigest()
                    status = item.get("status", "idle")
                    if status not in ("idle", "busy", "retry", "permission"):
                        raise ValueError("Unknown session status")
                    messages = item.get("messages", [])
                    if not isinstance(messages, list) or len(messages) > 200:
                        raise ValueError("Snapshot message limit exceeded")
                    clean = []
                    for message in messages:
                        if (
                            not isinstance(message, dict)
                            or message.get("role") not in ("user", "assistant", "tool")
                            or not isinstance(message.get("content"), str)
                            or len(message["content"]) > 64000
                        ):
                            raise ValueError("Invalid snapshot message")
                        clean.append({k: message[k] for k in ("role", "content")})
                    row = {
                        "id": sid,
                        "native_id": native,
                        "connector": connector,
                        "instance": instance,
                        "owner": principal["id"],
                        "client": "opencode",
                        "project": str(item.get("project", ""))[:500],
                        "title": str(item.get("title", native))[:200],
                        "host": str(hello.get("host", ""))[:200],
                        "status": status,
                        "connected": True,
                        "updated": time.time(),
                        "messages": clean,
                        "changes": review_changes(item["changes"]) if "changes" in item else None,
                    }
                    self.s.get_store().control_put("attached_sessions", sid, row)
                    pending = [
                        r
                        for r in self.s.get_store().control_list("client_commands")
                        if r["session"] == sid and r["status"] == "queued"
                    ]
                    if status == "idle" and pending:
                        row["status"] = "busy"
                        self.s.get_store().control_put("attached_sessions", sid, row)
                        await self.dispatch(
                            row, sorted(pending, key=lambda r: r["created"])[0]
                        )
                for old in self.s.get_store().control_list("attached_sessions"):
                    if old["connector"] == connector and old["native_id"] not in seen:
                        old["connected"] = False
                        self.s.get_store().control_put(
                            "attached_sessions", old["id"], old
                        )
        except (
            WebSocketDisconnect,
            ValueError,
            TypeError,
            KeyError,
            TimeoutError,
            ProviderError,
        ):
            try:
                await ws.close(code=4401)
            except (RuntimeError, WebSocketDisconnect):
                pass
        finally:
            if watcher:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            if connector and self.connections.get(connector) is ws:
                self.connections.pop(connector, None)
                for row in self.s.get_store().control_list("attached_sessions"):
                    if row["connector"] == connector:
                        row["connected"] = False
                        self.s.get_store().control_put(
                            "attached_sessions", row["id"], row
                        )
                for cmd in self.s.get_store().control_list("client_commands"):
                    if (
                        cmd["status"] in ("sent", "queued")
                        and self.session(cmd["session"])["connector"] == connector
                    ):
                        cmd["status"] = (
                            "unconfirmed" if cmd["status"] == "sent" else "cancelled"
                        )
                        self.s.get_store().control_put(
                            "client_commands", cmd["id"], cmd
                        )

    async def close(self):
        await asyncio.gather(
            *(ws.close(code=1001) for ws in list(self.connections.values())),
            return_exceptions=True,
        )


def install(server):
    manager = Connectors(server)
    router, host = APIRouter(), host_routes(server)
    router.add_api_websocket_route("/api/connectors/ws", manager.socket)

    @router.get("/api/client-sessions")
    async def sessions():
        return {
            "sessions": [
                {k: v for k, v in row.items() if k not in ("messages", "changes")}
                for row in server.get_store().control_list("attached_sessions", 200)
            ]
        }

    @router.get("/api/client-sessions/{sid}")
    async def session(sid: str):
        row = manager.session(sid)
        requests = [
            r
            for r in server.get_store().control_list("provider_requests", 100)
            if r["owner"] == row["owner"]
            and r.get("client", {}).get("instance") == row["instance"]
            and r.get("client", {}).get("session") == row["native_id"]
        ]
        traces = [
            {"request": r, "events": server.get_store().control_events(r["id"])}
            for r in requests[:20]
        ]
        actor = CURRENT.get()
        visible = {k: v for k, v in row.items() if k != "changes"}
        if server.vault.configured and actor and actor.role == "owner":
            visible["changes"] = row.get("changes")
        return visible | {
            "commands": [
                r
                for r in server.get_store().control_list("client_commands")
                if r["session"] == sid
            ],
            "arena_traces": traces,
        }

    @router.post("/api/client-sessions/{sid}/commands", status_code=202, dependencies=host)
    async def command(sid: str, req: Request):
        body = await server.json_object(req)
        if set(body) - {"action", "text"}:
            raise HTTPException(422, "Expected action and optional text")
        return await manager.command(sid, body.get("action"), body.get("text", ""))

    server.app.include_router(router)
    return manager
