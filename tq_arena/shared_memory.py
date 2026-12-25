"""What finished tasks and agent notes leave behind for the next agent.

Every text is kept in tqArena's own database first. With a Hindsight server set it also waits in `loom_memory_wait` until that
server has taken it: in order, one at a time, in the background, also after a restart. The number of the text goes along as
the document id, so a text that is sent again after a lost answer replaces itself. While the server is off, a search uses the
own database and says so. Errors of the server stay out of messages: they can name its address.
"""
import asyncio
import json
import time
import uuid
from datetime import datetime, timezone

import httpx

from . import memory_providers

TASKS, WAIT, LOG = "loom-tasks", "loom_memory_wait", "loom_memory_log"
PAUSE, LONGEST = 15, 600  # seconds until the next try, doubled each time
OFFLINE = "Hindsight does not answer. This was found with the word search inside tqArena."


def task_text(card):
    gate = card.get("gate_report") or {}
    return (f"Task '{card.get('title', '')}'" + (f" in project {card['project']}" if card.get("project") else "") +
            f" finished ({card['state']}). Goal: {card.get('goal', '')}. Gate: {gate.get('summary', 'none')}. "
            f"Result: {card.get('result') or ''}. Owner: {card.get('owner') or 'human'}. Commit: {card.get('commit') or 'none'}.")


class SharedMemory:
    def __init__(self, server):
        self.s, self.task, self.again = server, None, asyncio.Event()

    def store(self):
        return self.s.get_store()

    def settings(self):
        return memory_providers.DEFAULT | (self.store().control_get("settings", "memory") or {})

    def remote(self):
        """A Hindsight server is set. It may be off."""
        now = self.settings()
        return now["provider"] == "hindsight" and bool(now["url"])

    def provider(self):
        try:
            return memory_providers.provider(self.store(), self.settings(), self.s.vault)
        except Exception:  # the key cannot be read at the moment
            return memory_providers.Builtin(self.store())

    # keep -----------------------------------------------------------------------------------------------------------
    def keep(self, bank, text, context="", key=None):
        if self.settings()["provider"] == "none":
            return
        key, item = key or uuid.uuid4().hex, {"bank": bank, "text": text, "context": context, "t": time.time()}
        self.store().control_put("loom_memory", key, item)
        if self.remote():
            self.store().control_put(WAIT, key, item)
            self.send()

    def keep_task(self, card):
        if self.settings()["provider"] != "none":
            self.keep(TASKS, task_text(card), "loom task " + card["id"], card["id"])
            self.store().control_put(LOG, card["id"], {"t": time.time(), "note": "waiting" if self.remote() else "saved"})

    def waiting(self):
        return self.store()._q("SELECT count(*) AS n FROM control_records WHERE namespace=?", [WAIT])[0]["n"]

    def _oldest(self):
        rows = self.store()._q("SELECT key,body FROM control_records WHERE namespace=? ORDER BY updated,key LIMIT 1", [WAIT])
        return (rows[0]["key"], json.loads(rows[0]["body"])) if rows else None

    # send -----------------------------------------------------------------------------------------------------------
    def start(self):
        """Older versions gave up on a task that ended while the server was off, and wrote that down. Those are kept now."""
        for row in self.store()._q("SELECT key FROM control_records WHERE namespace=? AND CAST(body AS VARCHAR) LIKE '%\"failed: %' ORDER BY updated", [LOG]):
            if card := self.store().control_get("loom_tasks", row["key"]):
                self.keep_task(card)
        self.send()

    def send(self):
        """Never waits. A server that did not answer is tried again now instead of later."""
        self.again.set()
        if (self.task is None or self.task.done()) and self.remote() and self.waiting():
            try:
                self.task = asyncio.get_running_loop().create_task(self._send())
            except RuntimeError:  # called outside the server; the next start sends it
                pass

    async def _send(self):
        pause = PAUSE
        while self.remote():
            self.again.clear()
            try:
                server = memory_providers.provider(self.store(), self.settings(), self.s.vault)
                while found := self._oldest():
                    await self._one(server, *found)
                    pause = PAUSE
                return
            except Exception:  # off, not reachable, wrong key: it all waits
                pass
            try:
                await asyncio.wait_for(self.again.wait(), pause)
            except TimeoutError:
                pause = min(pause * 2, LONGEST)

    async def _one(self, server, key, item):
        note = "saved"
        try:
            await server.retain(item["bank"], item["text"], item["context"], key, datetime.fromtimestamp(item["t"], timezone.utc).isoformat())
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (400, 413, 422):
                raise
            note = "refused"  # it will never take this text, and the others must not wait behind it
        self.store().control_delete(WAIT, key)
        if item["bank"] == TASKS:
            self.store().control_put(LOG, key, {"t": time.time(), "note": note})

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    # search ---------------------------------------------------------------------------------------------------------
    async def search(self, banks, query, limit=5):
        """banks: {bank: what the results are called}. Returns provider, results and, when the server is off, a note."""
        async def ask(memory):
            return {"provider": memory.name, "results": [r | {"from": name} for bank, name in banks.items() for r in await memory.recall(bank, query, limit)]}
        memory = self.provider()
        try:
            found = await ask(memory)
        except Exception:
            memory = None
        if memory is None or (memory.name == "builtin" and self.remote()):
            return await ask(memory_providers.Builtin(self.store())) | {"note": OFFLINE}
        return found
