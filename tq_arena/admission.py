"""Per-engine admission: several requests at once on engines with several slots, the human's work first."""
import asyncio
import contextlib
import itertools
import time

import httpx

INTERACTIVE, TASK, BACKGROUND = 0, 1, 2
PRIORITIES = {"interactive": INTERACTIVE, "task": TASK, "background": BACKGROUND}
PROBE_TTL = 30.0
MAX_PARALLEL = 64


def engine_key(eng):
    return str(eng.get("host_gpu") or eng["base_url"])


def _root(url):
    url = url.rstrip("/")
    return url[:-3] if url.endswith("/v1") else url


class EngineAdmission:
    """Admits engine calls per engine key (host_gpu or base_url).

    Capacity is the engine's `parallel` setting, else the slot count it reports (tqserve GET /admin/slots,
    llama.cpp GET /slots), else 1. Interactive work may use every slot; task and background work leave the
    last one free (capacity - 1, at least 1). Chat panes are counted but never queued here.
    """

    def __init__(self, server):
        self.s = server
        self.held = {}
        self.waiters = {}
        self.caps = {}
        self.seq = itertools.count()

    def chat_count(self, key):
        runs = getattr(self.s, "active_runs", None) or {}
        return sum(1 for i in runs.values() if i.get("engine_key") == key and not (i.get("task") and i["task"].done()))

    @staticmethod
    def limit(capacity, priority):
        return capacity if priority == INTERACTIVE else max(1, capacity - 1)

    async def capacity(self, eng):
        value = eng.get("parallel")
        if type(value) is int and 1 <= value <= MAX_PARALLEL:
            return value
        key = engine_key(eng)
        cached = self.caps.get(key)
        if cached and time.monotonic() - cached[0] < PROBE_TTL:
            return cached[1]
        found = await self._probe(eng)
        self.caps[key] = (time.monotonic(), found)
        return found

    async def _probe(self, eng):
        kind, url = eng.get("kind"), eng.get("base_url", "")
        if kind not in ("tqserve", "llama.cpp") or not url.startswith(("http://", "https://")):
            return 1
        headers = self.s._auth(eng) if hasattr(self.s, "_auth") else {}
        try:
            async with httpx.AsyncClient(timeout=2) as client:
                if kind == "tqserve":
                    r = await client.get(_root(url) + "/admin/slots", headers=headers)
                    r.raise_for_status()
                    slots = r.json().get("slots")
                else:
                    r = await client.get(_root(url) + "/slots", headers=headers)
                    r.raise_for_status()
                    slots = len(r.json())
        except (httpx.HTTPError, ValueError, TypeError, AttributeError):
            return 1
        return slots if type(slots) is int and 1 <= slots <= MAX_PARALLEL else 1

    def _admit(self, key):
        queue = self.waiters.get(key, [])
        queue.sort(key=lambda w: (w["priority"], w["seq"]))
        for w in list(queue):
            if w["future"].done():  # cancelled while waiting; its task removes nothing twice
                queue.remove(w)
                continue
            # one-call-at-a-time engines keep the old rule: chat windows never hold up other work there
            busy = self.held.get(key, 0) + (self.chat_count(key) if w["capacity"] > 1 else 0)
            if busy < self.limit(w["capacity"], w["priority"]):
                queue.remove(w)
                self.held[key] = self.held.get(key, 0) + 1
                w["future"].set_result(True)
        if not queue:
            self.waiters.pop(key, None)

    def poke(self, key):
        if key in self.waiters:
            self._admit(key)

    @contextlib.asynccontextmanager
    async def slot(self, eng, priority="task"):
        """Hold one place on the engine; `info` gets queue_ms and the capacity used."""
        level = PRIORITIES[priority]
        key = engine_key(eng)
        start = time.perf_counter()
        capacity = await self.capacity(eng)
        future = asyncio.get_running_loop().create_future()
        waiter = {"priority": level, "seq": next(self.seq), "capacity": capacity, "future": future}
        self.waiters.setdefault(key, []).append(waiter)
        self._admit(key)
        try:
            await future
        except BaseException:
            if future.done() and not future.cancelled():
                self._release(key)
            else:
                future.cancel()
                queue = self.waiters.get(key, [])
                if waiter in queue:
                    queue.remove(waiter)
                self.poke(key)
            raise
        info = {"queue_ms": (time.perf_counter() - start) * 1000, "capacity": capacity, "priority": priority}
        try:
            yield info
        finally:
            self._release(key)

    def _release(self, key):
        self.held[key] = max(0, self.held.get(key, 0) - 1)
        if not self.held[key]:
            self.held.pop(key, None)
        self.poke(key)

    def status(self):
        keys = set(self.held) | set(self.waiters) | {k for k in self.caps}
        return {k: {"held": self.held.get(k, 0), "chat": self.chat_count(k), "waiting": len(self.waiters.get(k, [])),
                    "capacity": (self.caps.get(k) or (0, None))[1]} for k in sorted(keys)}
