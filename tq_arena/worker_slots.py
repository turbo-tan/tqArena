"""Opt-in fleet slot claims for worker turns on a pinned tqserve endpoint."""

import asyncio
import json
from contextlib import asynccontextmanager
import os
from urllib.parse import urlsplit
import uuid

import httpx



def machines():
    """TQ_ARENA_FLEET_MACHINES: JSON {"machine": "host the tqserve runs on"}, e.g. {"gpu-box": "10.0.0.20"}."""
    try:
        value = json.loads(os.getenv("TQ_ARENA_FLEET_MACHINES") or "{}")
    except ValueError:
        return {}
    return {str(k): str(v) for k, v in value.items()} if isinstance(value, dict) else {}


def board():
    url = os.getenv("TQ_ARENA_FLEET_BOARD", "")
    if not url:
        raise ValueError("Set TQ_ARENA_FLEET_BOARD to the slots board URL")
    return url


def validate_endpoint(engine, machine):
    if (machine not in machines() or engine.get("kind") != "tqllm"
            or urlsplit(engine.get("base_url", "")).hostname != machines()[machine]):
        raise ValueError("Reserved worker needs a tqserve profile pinned to its requested machine")


SLOT_SCHEMA = {"type": "function", "function": {"name": "fleet_slots",
    "description": "Get the GPU reservation state from the fleet board.",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}}


def enabled():
    return os.getenv("TQ_ARENA_FLEET_SLOTS") == "1"


async def snapshot():
    import time
    async with httpx.AsyncClient(base_url=board(), trust_env=False, timeout=5) as client:
        response = await client.get("/api/schedule")
        response.raise_for_status()
        return {"observed_unix": time.time(), "gpus": [
            {"machine": row["machine"], "state": row["state"], "queue": len(row.get("queue", []))}
            for row in response.json()["slots"] if row.get("resource") == "gpu"
        ]}


@asynccontextmanager
async def hold(machine, task_id, *, transport=None):
    if not enabled():
        raise ValueError("Fleet slots are disabled on this Arena instance")
    holder = "tqarena-" + uuid.uuid4().hex
    async with httpx.AsyncClient(base_url=board(), trust_env=False, timeout=25, transport=transport) as client:
        claim = wait = None
        try:
            signup = asyncio.create_task(client.post("/api/wait", json={
                "machine": machine, "resource": "gpu", "holder": holder,
                "task": "tqArena task " + task_id, "hours": 0.1, "priority": 1,
            }, timeout=10))
            try:
                response = await asyncio.shield(signup)
            except asyncio.CancelledError:
                response = await signup
                if response.is_success:
                    status = response.json()
                    wait = status.get("wait")
                    claim = status.get("claim", {}).get("id")
                raise
            response.raise_for_status()
            status = response.json()
            wait = status.get("wait")
            while "claim" not in status:
                if not wait or status.get("cancelled"):
                    raise RuntimeError("Slot wait ended without a claim")
                response = await client.get("/api/wait", params={"id": wait, "timeout": 15})
                response.raise_for_status()
                status = response.json()
            claim = status["claim"]["id"]
            response = await client.get("/api/claim", params={"id": claim})
            response.raise_for_status()
            verified = response.json()
            if (verified.get("live") is not True or verified.get("holder") != holder
                    or verified.get("machine") != machine or verified.get("resource") != "gpu"):
                raise RuntimeError("GPU claim is not live")
            yield claim
        finally:
            if wait and not claim:
                response = await client.post("/api/cancel", json={"id": wait, "holder": holder}, timeout=10)
                if response.status_code == 404:
                    # The board can grant the queued claim while cancellation is in flight.
                    response = await client.get("/api/wait", params={"id": wait, "timeout": 0}, timeout=10)
                    if response.is_success:
                        claim = response.json().get("claim", {}).get("id")
                else:
                    response.raise_for_status()
            if claim:
                response = await client.post("/api/release", json={
                    "id": claim, "holder": holder, "note": "tqArena built-in worker turn exited",
                }, timeout=10)
                response.raise_for_status()
