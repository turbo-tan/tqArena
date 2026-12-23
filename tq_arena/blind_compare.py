"""Saved prompts and verdicts for two completed, matching chat runs."""
import re
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

SETS = "blind_compare_sets"
VOTES = "blind_compare_votes"
TRIAL = r"blind-[a-z0-9-]{10,80}"
MAX_SETS = 24
MAX_PROMPTS = 24


class SavedPrompt(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=20000)


class Verdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    a: str = Field(pattern=r"^[a-f0-9]{32}$")
    b: str = Field(pattern=r"^[a-f0-9]{32}$")
    vote: Literal["A", "B", "tie"]
    profiles: tuple[str, str] | None = None


def pair(store, ids):
    runs = [store.run(rid) for rid in ids]
    if any(not run or run["status"] != "completed" or not run.get("comparison") for run in runs):
        raise HTTPException(409, "Both comparison runs must be complete")
    a, b = runs
    if (a["session_id"] != b["session_id"] or (a["pane_id"], b["pane_id"]) != ("blind-a", "blind-b")
            or a["comparison"]["prompt"] != b["comparison"]["prompt"]):
        raise HTTPException(409, "Choose two sides from the same comparison")
    return a, b


def reveal(record, runs):
    return record | {
        "prompt": runs[0]["comparison"]["prompt"],
        "sides": [{
            "engine": run["comparison"]["engine"],
            "model": run["comparison"]["model"],
            "content": run["content"],
            "metrics": run["metrics"],
        } for run in runs],
    }


def install(server):
    router = APIRouter(prefix="/api/compare")

    @router.get("/sets")
    async def list_sets():
        return {"items": server.get_store().control_list(SETS, MAX_SETS)}

    @router.post("/sets")
    async def save_prompt(payload: SavedPrompt):
        store = server.get_store()
        sets = store.control_list(SETS, MAX_SETS)
        found = next((row for row in sets if row["name"].casefold() == payload.name.casefold()), None)
        if found is None:
            if len(sets) >= MAX_SETS:
                raise HTTPException(409, "Remove a prompt set before creating another")
            found = {"id": uuid.uuid4().hex, "name": payload.name, "prompts": []}
        if payload.prompt not in found["prompts"]:
            if len(found["prompts"]) >= MAX_PROMPTS:
                raise HTTPException(409, "This prompt set is full")
            found["prompts"].append(payload.prompt)
            store.control_put(SETS, found["id"], found)
        return found

    @router.delete("/sets/{ident}", status_code=204)
    async def delete_set(ident: str):
        server.get_store().control_delete(SETS, ident)

    @router.get("/votes")
    async def list_votes():
        store = server.get_store()
        items = []
        sets = store.control_list(SETS, MAX_SETS)
        for item in store.control_list(VOTES, 25):
            run = store.run(item["run_ids"][0])
            if run and run.get("comparison"):
                text = run["comparison"]["prompt"]
                row = {"id": item["id"], "vote": item["vote"], "prompt": text[:100]}
                if "profiles" in item:
                    row.update(profiles=item["profiles"], elapsed=item["elapsed"],
                               sets=[group["id"] for group in sets if text in group["prompts"]])
                items.append(row)
        return {"items": items}

    @router.get("/votes/{ident}")
    async def get_vote(ident: str):
        store = server.get_store()
        record = store.control_get(VOTES, ident)
        if not record:
            raise HTTPException(404, "Comparison verdict not found")
        return reveal(record, pair(store, record["run_ids"]))

    @router.post("/votes")
    async def save_vote(payload: Verdict):
        store = server.get_store()
        ids = [payload.a, payload.b]
        runs = pair(store, ids)
        key = runs[0]["session_id"]
        record = {"id": key, "vote": payload.vote, "run_ids": ids}
        if payload.profiles:
            profiles = {p["id"]: p for p in server.load_profiles()}
            if len(set(payload.profiles)) != 2:
                raise HTTPException(422, "Choose two distinct profiles")
            for pid, run in zip(payload.profiles, runs):
                profile = profiles.get(pid)
                cmp = run["comparison"]
                if (not profile or profile["engine"] != cmp.get("engine_id")
                        or (profile["model"] and profile["model"] != cmp["model"])):
                    raise HTTPException(409, "The comparison profiles changed")
            record.update(profiles=list(payload.profiles),
                          elapsed=[(r.get("metrics") or {}).get("total_ms") for r in runs])
        if not store.control_put_if_absent(VOTES, key, record):
            old = store.control_get(VOTES, key)
            if old != record:
                raise HTTPException(409, "This comparison already has a vote")
        return reveal(record, runs)

    @router.get("/waiting")
    async def waiting(a: str, b: str):
        """Two answers without a vote, without names. Null when they are gone or have a vote."""
        store = server.get_store()
        try:
            runs = pair(store, [a, b])
        except HTTPException:
            return {"waiting": None}
        if store.control_get(VOTES, runs[0]["session_id"]):
            return {"waiting": None}
        return {"waiting": {"prompt": runs[0]["comparison"]["prompt"], "sides": [{"content": run["content"]} for run in runs]}}

    @router.delete("/waiting/{sid}", status_code=204)
    async def discard(sid: str):
        """Delete a comparison that was stopped or skipped. One with a vote stays."""
        if not re.fullmatch(TRIAL, sid) or server.get_store().control_get(VOTES, sid):
            raise HTTPException(409, "Only a comparison without a vote can be skipped")
        store = server.get_store()
        for rid, item in list(server.active_runs.items()):
            if item.get("session_id") == sid and store.run(rid):
                await server.cancel(rid)
        if store.session(sid):
            await server.delete_session(sid)

    server.app.include_router(router)


def comparison_metadata(session_id, pane_id, engine, model, prompt):
    if re.fullmatch(TRIAL, session_id) and pane_id in {"blind-a", "blind-b"}:
        return {"comparison": {"engine_id": engine["id"], "engine": engine.get("name") or engine["id"], "model": model, "prompt": prompt}}
    return {}
