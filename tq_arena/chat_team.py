"""One chat turn with independent model contributions and a lead reply."""

import asyncio
import json
import time
from contextlib import aclosing

import httpx
from fastapi import APIRouter, HTTPException, Request

NAMESPACE = "chat_teams"
MAX_MEMBERS = 4


def validate(value, server):
    if not isinstance(value, list) or len(value) > MAX_MEMBERS:
        raise HTTPException(422, "Choose up to four models")
    result = []
    names = set()
    for member in value:
        if not isinstance(member, dict):
            raise HTTPException(422, "Invalid team member")
        engine, model, name = (member.get(key) for key in ("engine", "model", "name"))
        if not all(isinstance(v, str) for v in (engine, model, name)):
            raise HTTPException(422, "Invalid team member")
        name = name.strip()
        if not engine or not name or len(name) > 80 or len(model) > 512:
            raise HTTPException(422, "Invalid model or team member name")
        if name.casefold() in names:
            raise HTTPException(422, "Choose distinct team member names")
        if server._engine(engine).get("role") == "embedding":
            raise HTTPException(422, "Choose a chat model")
        names.add(name.casefold())
        result.append({"engine": engine, "model": model, "name": name})
    if len(result) == 1:
        raise HTTPException(422, "A team needs at least two models")
    return result


def retry_contributions(store, sid, pid, message_id, parent, prompt):
    if not isinstance(message_id, str):
        raise HTTPException(422, "Invalid team reply")
    try:
        path = store.history(sid, pid, message_id)
    except ValueError as exc:
        raise HTTPException(404, "Team reply not found") from exc
    if not path or path[-1].get("status") != "failed" or "team_contributions" not in path[-1]:
        raise HTTPException(409, "Only a failed lead reply can be retried")
    user = next((m for m in reversed(path[:-1]) if m.get("role") == "user"), {})
    if user.get("parent_id") != parent or user.get("content") != prompt:
        raise HTTPException(409, "The original prompt is required to retry the lead")
    return path[-1]["team_contributions"]


async def contribute(server, client, member, prompt, cap, report):
    result = {**member, "content": "", "status": "failed"}
    start = time.perf_counter()
    try:
        engine = server._engine(member["engine"])
        body = {
            "model": member["model"] or engine.get("model") or "default",
            "messages": [
                {"role": "system", "content": "Give an independent, concise contribution to the user's question. Another model will synthesize the answer."},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": cap,
            "stream": True,
        }
        state = {"t_first": None, "t_last": None, "n_deltas": 0}
        async with asyncio.timeout(180), server.rooms_manager.admission.slot(engine, "task"):
            async with aclosing(server._stream_once(client, engine, body, start, state)) as stream:
                async for raw in stream:
                    event = json.loads(raw[6:])
                    if event["type"] == "content":
                        result["content"] += event["text"]
                        if len(result["content"]) > 12000:
                            result["content"] = result["content"][:12000]
                            break
        if result["content"].strip():
            result["status"] = "completed"
    except asyncio.CancelledError:
        result["status"] = "cancelled"
        report(result)
        raise
    except (ValueError, RuntimeError, HTTPException, httpx.HTTPError, TimeoutError):
        result["content"] = ""
    report(result)
    return result


def install(server):
    router = APIRouter()

    @router.put("/api/sessions/{sid}/team")
    async def save_team(sid: str, request: Request):
        store = server.get_store()
        if not store.session(sid):
            raise HTTPException(404, "Unknown session")
        if any(run["session_id"] == sid for run in server.active_runs.values()):
            raise HTTPException(409, "Wait for the current reply before changing the team")
        roster = validate(await request.json(), server)
        store.control_put(NAMESPACE, sid, roster)
        return {"team": roster}

    server.app.include_router(router)
