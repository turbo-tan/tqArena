"""Tool providers: built-in web_search and MCP servers (stdio or streamable HTTP)."""

import asyncio
import html
import json
import os
import re
import uuid
from contextlib import AsyncExitStack

import httpx

from .redact import redact_secrets

WEB_SEARCH_SCHEMA = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "Search the web and return the top results (title, url, snippet). This is live access to current information. "
                       "Call it for anything that changes or that you may not know, such as weather, news, prices, opening times, "
                       "sports results or new products, instead of saying that you cannot look it up.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "max_results": {"type": "integer", "default": 5},
            },
            "required": ["query"],
        },
    },
}


def own_ids(calls, state):
    """An id for every tool call that no other call of the same answer has. Some servers, tqserve too, start at call_0 again in
    each step, and the page and the history find a result by its id. "state" lives as long as the answer."""
    seen = state.setdefault("call_ids", set())
    for call in calls:
        if not call["id"] or call["id"] in seen:
            call["id"] = uuid.uuid4().hex
        seen.add(call["id"])
    return calls


async def web_search(query: str, max_results: int = 5, cfg: dict | None = None) -> str:
    cfg = cfg or {}
    provider = cfg.get("provider", "duckduckgo")
    query = query.strip()
    max_results = max(1, min(int(max_results), 10))
    if not query:
        return json.dumps({"error": "Search query is empty."})
    if provider == "mock" and os.environ.get("TQ_ARENA_TEST_MODE") != "1":
        raise ValueError("Mock search is only available in test mode")
    if provider not in ("mock", "searxng", "tavily", "duckduckgo"):
        raise ValueError("Unknown search provider")
    if provider == "mock":
        return json.dumps(
            [
                {
                    "title": f"Mock result {i + 1} for {query}",
                    "url": f"https://example.com/{i}",
                    "snippet": "Mock snippet used while developing the UI.",
                }
                for i in range(max_results)
            ]
        )
    async with httpx.AsyncClient(timeout=15, follow_redirects=(provider == "duckduckgo")) as c:
        if provider == "searxng":
            url = (cfg.get("url") or "").strip().rstrip("/")
            if not url:
                return json.dumps(
                    {"error": "Configure the SearXNG URL in Tool settings."}
                )
            r = await c.get(url + "/search", params={"q": query, "format": "json"})
            r.raise_for_status()
            res = [
                {
                    "title": x.get("title"),
                    "url": x.get("url"),
                    "snippet": x.get("content"),
                }
                for x in r.json().get("results", [])[:max_results]
            ]
        elif provider == "tavily":
            if not cfg.get("api_key"):
                return json.dumps(
                    {"error": "Configure a Tavily API key in Tool settings."}
                )
            r = await c.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": cfg.get("api_key"),
                    "query": query,
                    "max_results": max_results,
                },
            )
            r.raise_for_status()
            res = [
                {
                    "title": x.get("title"),
                    "url": x.get("url"),
                    "snippet": x.get("content"),
                }
                for x in r.json().get("results", [])[:max_results]
            ]
        else:  # duckduckgo html endpoint, no key
            r = await c.post(
                "https://html.duckduckgo.com/html/",
                data={"q": query},
                headers={"User-Agent": "Mozilla/5.0 tq-arena"},
            )
            r.raise_for_status()
            res = []
            for m in re.finditer(
                r'class="result__a" href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>',
                r.text,
                re.S,
            ):
                strip = lambda s: html.unescape(re.sub("<[^>]+>", "", s)).strip()
                res.append(
                    {
                        "title": strip(m[2]),
                        "url": html.unescape(m[1]),
                        "snippet": strip(m[3]),
                    }
                )
                if len(res) >= max_results:
                    break
    if not res:
        return json.dumps(
            {
                "error": f"{provider} returned no results. Check its configuration or try another provider."
            }
        )
    return json.dumps(res)


ICON_KINDS = ((b"\x89PNG", "image/png"), (b"\0\0\1\0", "image/x-icon"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"))
_icons: dict[str, tuple[bytes, str] | None] = {}


async def site_icon(host, cfg=None):
    """(bytes, type) of a site's icon, or None. Only for DuckDuckGo searches, whose provider already knows the sites:
    with any other provider nobody outside is told which sites were found."""
    if (cfg or {}).get("provider", "duckduckgo") != "duckduckgo" or not re.fullmatch(r"(?=.{4,253}$)([a-z0-9-]{1,63}\.)+[a-z]{2,63}", host):
        return None
    if host not in _icons:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"https://icons.duckduckgo.com/ip3/{host}.ico")
        except httpx.HTTPError:
            return None  # asked again next time
        kind = next((kind for start, kind in ICON_KINDS if r.content.startswith(start)), None)
        if len(_icons) >= 500:
            _icons.clear()
        _icons[host] = (r.content, kind) if r.status_code == 200 and kind and len(r.content) <= 100_000 else None
    return _icons[host]


def model_name(sid, tool):
    """The name a model sees. Some engines lose a call when the name has a hyphen or a dot, so it has none."""
    return re.sub(r"[^A-Za-z0-9_]", "_", f"{sid}__{tool}")


class MCPPool:
    """Each connection and its cancellation scope belongs to one persistent task."""

    def __init__(self):
        self.sessions = {}
        self.errors = {}
        self.configs = {}
        self.failed = {}  # the configuration that did not start; not tried again until it changes or is restarted
        self.lock = asyncio.Lock()

    async def _connect(self, srv):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp.client.streamable_http import streamable_http_client

        stack = AsyncExitStack()
        try:
            if srv.get("transport") == "http":
                client = None
                if srv.get("headers"):
                    try:
                        import httpx2 as transport_httpx
                    except ImportError:
                        transport_httpx = httpx
                    client = await stack.enter_async_context(
                        transport_httpx.AsyncClient(headers=srv["headers"])
                    )
                streams = await stack.enter_async_context(
                    streamable_http_client(srv["url"], http_client=client)
                )
                read, write = streams[:2]
            else:
                params = StdioServerParameters(
                    command=srv["command"],
                    args=srv.get("args", []),
                    env=srv.get("env") or None,
                )
                read, write = await stack.enter_async_context(stdio_client(params))
            session = await stack.enter_async_context(ClientSession(read, write))
            await asyncio.wait_for(session.initialize(), 20)
            tools = (await asyncio.wait_for(session.list_tools(), 20)).tools
            return stack, session, tools
        except BaseException:
            await stack.aclose()
            raise

    async def _worker(self, srv, queue, ready):
        stack = None
        try:
            stack, session, tools = await self._connect(srv)
            ready.set_result(tools)
            while True:
                item = await queue.get()
                if item is None:
                    break
                name, args, future = item
                try:
                    result = await asyncio.wait_for(session.call_tool(name, args), 30)
                    texts = [
                        (
                            c.text
                            if getattr(c, "type", "") == "text"
                            else f"[{c.type} content]"
                        )
                        for c in result.content
                    ]
                    error = getattr(
                        result, "is_error", getattr(result, "isError", False)
                    )
                    content = "\n".join(texts)
                    if error:
                        content = json.dumps({"error": content or "MCP tool failed"})
                    if not future.done():
                        future.set_result(content)
                except Exception as exc:
                    if not future.done():
                        future.set_exception(exc)
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)
        finally:
            if stack:
                await stack.aclose()
            while not queue.empty():
                item = queue.get_nowait()
                if item and not item[2].done():
                    item[2].set_exception(RuntimeError("MCP connection closed"))

    async def sync(self, servers):
        async with self.lock:
            wanted = {s["id"]: s for s in servers if s.get("enabled", True)}
            for sid in list(self.sessions):
                if sid not in wanted or self.configs.get(sid) != wanted[sid]:
                    await self._close(sid)
            self.errors = {
                sid: error for sid, error in self.errors.items() if sid in wanted
            }
            self.failed = {sid: srv for sid, srv in self.failed.items() if wanted.get(sid) == srv}
            for sid, srv in wanted.items():
                if sid in self.sessions or sid in self.failed:
                    continue
                queue = asyncio.Queue()
                ready = asyncio.get_running_loop().create_future()
                task = asyncio.create_task(self._worker(srv, queue, ready))
                try:
                    tools = await asyncio.wait_for(asyncio.shield(ready), 25)
                    self.sessions[sid] = (queue, task, tools)
                    self.configs[sid] = json.loads(json.dumps(srv))
                    self.errors.pop(sid, None)
                except BaseException as exc:
                    if not ready.done():
                        ready.cancel()
                    queue.put_nowait(None)
                    if not task.done():
                        task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    if not isinstance(exc, Exception):
                        raise
                    while isinstance(exc, BaseExceptionGroup):
                        exc = exc.exceptions[0]  # the cause, not "unhandled errors in a TaskGroup"
                    self.errors[sid] = f"{type(exc).__name__}: {exc}"
                    self.failed[sid] = json.loads(json.dumps(srv))

    async def _close(self, sid):
        queue, task, _ = self.sessions.pop(sid)
        queue.put_nowait(None)
        try:
            await asyncio.wait_for(asyncio.shield(task), 35)
        except TimeoutError:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.configs.pop(sid, None)

    async def restart(self, sid, servers):
        async with self.lock:
            self.failed.pop(sid, None)
            if sid in self.sessions:
                await self._close(sid)
        await self.sync(servers)

    def schemas(self, enabled_ids=None):
        result = []
        for sid, (_, task, tools) in self.sessions.items():
            if task.done() or (enabled_ids is not None and sid not in enabled_ids):
                continue
            for tool in tools:
                result.append(
                    {
                        "type": "function",
                        "function": {
                            "name": model_name(sid, tool.name),
                            "description": tool.description or "",
                            "parameters": getattr(tool, "input_schema", None)
                            or getattr(tool, "inputSchema", None)
                            or {"type": "object", "properties": {}},
                        },
                    }
                )
        return result

    def status(self):
        return {
            sid: {"ok": not task.done(), "tools": [t.name for t in tools],
                  "about": {t.name: (t.description or "").strip().split("\n")[0][:200] for t in tools}}
            for sid, (_, task, tools) in self.sessions.items()
        } | {sid: {"ok": False, "error": e} for sid, e in self.errors.items()}

    async def call(self, qualified, args):
        # The exact name first: an answer that was saved earlier, and two tools that differ only in a hyphen.
        known = [(sid, tool.name) for sid, (_, _, tools) in self.sessions.items() for tool in tools]
        found = [key for key in known if "__".join(key) == qualified] or [key for key in known if model_name(*key) == qualified]
        if not found:
            sid = qualified.partition("__")[0]
            raise ValueError("Unknown or unavailable MCP tool" if sid in self.sessions else f"MCP server {sid} is not connected")
        if len(found) > 1:
            raise ValueError("Two tools have the same name for a model. Change the short name of one tool server")
        sid, name = found[0]
        queue, task, _ = self.sessions[sid]
        if task.done():
            raise ValueError("Unknown or unavailable MCP tool")
        future = asyncio.get_running_loop().create_future()
        await queue.put((name, args, future))
        return await asyncio.wait_for(future, 35)

    async def close_all(self):
        async with self.lock:
            for sid in list(self.sessions):
                await self._close(sid)
