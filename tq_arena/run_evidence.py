"""Run provenance and the read-only tqserve hardware sample."""
import asyncio
import json
import math
from urllib.parse import urlsplit, urlunsplit

import httpx
from fastapi import APIRouter


def connection(engine):
    address = engine.get("base_url") or ""
    if address == "mock":
        endpoint = "Arena test fixture"
    elif address in {"codex", "claude"}:
        endpoint = "Program on the tqArena computer"
    else:
        url = urlsplit(address)
        endpoint = url.netloc.rsplit("@", 1)[-1]
        if url.hostname in {"localhost", "127.0.0.1", "::1"}:
            endpoint = f"The tqArena computer ({endpoint})"
    return {"name": engine.get("name") or engine["id"], "endpoint": endpoint}


def hardware_values(snapshot):
    hardware = snapshot.get("hardware") if isinstance(snapshot, dict) else None
    if not isinstance(hardware, dict):
        return {}
    fields = ("sample_age_ms", "ram_used_bytes", "ram_total_bytes",
              "gpu_used_bytes", "gpu_total_bytes", "gpu_celsius")
    values = {
        field: value for field in fields
        if type(value := hardware.get(field)) in (int, float)
        and 0 <= value <= 10**18 and math.isfinite(value)
    }
    name = hardware.get("device_name")
    if isinstance(name, str):
        values["device_name"] = name[:128]
    return values


def install(server):
    router = APIRouter()

    @router.get("/api/engines/{eid}/hardware")
    async def engine_hardware(eid: str):
        engine = server._engine(eid)
        if engine.get("kind") != "tqllm":
            return {"hardware": None}
        url = urlsplit(engine["base_url"])
        if url.scheme not in {"http", "https"} or not url.hostname:
            return {"hardware": None}
        # The monitor lives beside the API. Preserve a reverse proxy's path prefix.
        prefix = url.path.rstrip("/").removesuffix("/v1")
        snapshot_url = urlunsplit((url.scheme, url.netloc, prefix + "/api/monitor/v1/snapshot", "", ""))
        try:
            chunks = bytearray()
            async with asyncio.timeout(4), httpx.AsyncClient(timeout=3, follow_redirects=False) as client:
                async with client.stream("GET", snapshot_url, headers=server._auth(engine)) as response:
                    response.raise_for_status()
                    async for chunk in response.aiter_bytes(16 * 1024):
                        chunks.extend(chunk)
                        if len(chunks) > 1024 * 1024:
                            return {"hardware": None}
            hardware = hardware_values(json.loads(chunks))
        except (httpx.HTTPError, TimeoutError, ValueError):
            hardware = {}
        return {"hardware": hardware or None}

    server.app.include_router(router)
