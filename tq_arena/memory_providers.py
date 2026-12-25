"""Loom memory providers: where task results and agent notes are remembered and searched.

`hindsight` (default when configured): a Hindsight server (vectorize-io/hindsight, MIT) over its REST API; banks
`loom-tasks` (closed tasks, shared) and `agent-<name>` (an agent's own notes). `builtin`: a small keyword store in
Arena's own database. It holds every text; shared_memory.py sends them on and searches here while the server is off.
`none`: nothing is kept.

The provider key is never stored in Arena's database: settings hold the path of a key file (chmod 600).
"""

import ipaddress
import os
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .redact import parse_ip

PROVIDERS = ("hindsight", "builtin", "none")
DEFAULT = {"provider": "hindsight", "url": "", "key_file": "", "project_sync": False, "embedding_engine_id": "", "embedding_model": ""}  # hindsight without a URL falls back to builtin


class MemoryError_(Exception):
    pass


class Builtin:
    name = "builtin"

    def __init__(self, store):
        self.store = store

    async def retain(self, bank, content, context=""):
        self.store.control_put("loom_memory", uuid.uuid4().hex, {"bank": bank, "text": content, "context": context, "t": time.time()})
        return {"ok": True}

    async def recall(self, bank, query, limit=5):
        words = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 2}
        rows = [r for r in self.store.control_list("loom_memory", 10000) if r["bank"] == bank]
        scored = sorted(((sum(w in r["text"].lower() for w in words), r["t"], r) for r in rows), key=lambda x: (-x[0], -x[1]))
        return [{"text": r["text"], "context": r.get("context", "")} for s, _, r in scored[:limit] if s > 0]


class Hindsight:
    name = "hindsight"

    def __init__(self, url, key):
        self.url = url.rstrip("/")
        self.headers = {"Authorization": "Bearer " + key} if key else {}
        self.banks = set()

    async def _bank(self, client, bank):
        if bank not in self.banks:
            r = await client.put(f"{self.url}/v1/default/banks/{bank}", json={"name": bank}, headers=self.headers)
            r.raise_for_status()
            self.banks.add(bank)

    async def retain(self, bank, content, context="", document=None, when=None):
        """document: a text with the same number replaces the one before."""
        more = ({"document_id": document} if document else {}) | ({"timestamp": when} if when else {})
        async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=3)) as client:
            await self._bank(client, bank)
            r = await client.post(f"{self.url}/v1/default/banks/{bank}/memories", headers=self.headers,
                                  json={"items": [{"content": content, "context": context} | more]})
            r.raise_for_status()
            return {"ok": True}

    async def recall(self, bank, query, limit=5):
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=3)) as client:
            await self._bank(client, bank)
            r = await client.post(f"{self.url}/v1/default/banks/{bank}/memories/recall", headers=self.headers, json={"query": query})
            r.raise_for_status()
            return [{"text": x.get("text", ""), "context": x.get("context") or ""} for x in r.json().get("results", [])[:limit]]

    async def health(self):
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(f"{self.url}/health")
            return r.status_code == 200


class Disabled:
    name = "none"

    async def retain(self, bank, content, context=""):
        return {"ok": False}

    async def recall(self, bank, query, limit=5):
        return []


def validate(value):
    if not isinstance(value, dict) or set(value) - set(DEFAULT):
        raise ValueError("Unknown memory setting")
    value = DEFAULT | value
    if value["provider"] not in PROVIDERS:
        raise ValueError("Provider is hindsight, builtin or none")
    if value["provider"] == "hindsight":
        if not re.fullmatch(r"https?://[^\s/]+(:\d+)?(/[^\s]*)?", value["url"] or ""):
            raise ValueError("Hindsight needs its server URL, e.g. http://hindsight-host:18888")
        if value["key_file"] and not Path(os.path.expanduser(value["key_file"])).is_file():
            raise ValueError("Key file not found")
        if value["project_sync"]:
            parsed = urlsplit(value["url"])
            host = parse_ip(parsed.hostname)
            if host is None:
                raise ValueError("Project Hindsight needs a local IP address")
            local = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
            if parsed.username or parsed.password or parsed.query or parsed.fragment or not (
                host.is_loopback or any(host.version == net.version and host in net for net in (ipaddress.ip_network(n) for n in local))
            ):
                raise ValueError("Project Hindsight needs a local URL without credentials")
    for field in ("embedding_engine_id", "embedding_model"):
        if not isinstance(value[field], str) or len(value[field]) > 300:
            raise ValueError("Invalid project embeddings setting")
    if bool(value["embedding_engine_id"]) != bool(value["embedding_model"]):
        raise ValueError("Project embeddings require an engine and model")
    if type(value["project_sync"]) is not bool:
        raise ValueError("Project Hindsight setting must be boolean")
    return value


def provider(store, settings, vault=None):
    s = DEFAULT | (settings or {})
    if s["provider"] == "none":
        return Disabled()
    if s["provider"] == "hindsight" and s["url"]:
        if s.get("key_ciphertext"):
            if vault is None:
                raise PermissionError("Credential vault required")
            return Hindsight(s["url"], vault.decrypt_record(s["key_ciphertext"])["key"])
        key = Path(os.path.expanduser(s["key_file"])).read_text().strip() if s["key_file"] else ""
        return Hindsight(s["url"], key)
    return Builtin(store)
