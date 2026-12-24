"""Authenticated virtual models; coding tools always execute in the caller."""

import asyncio
from contextlib import aclosing

import anyio
import copy
import hashlib
import json
import re
import secrets
import time
import uuid
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from .prompts import assistant_prompt
from .local_owner import host_routes
from .store import validate_params, validate_import_message

DEFAULT = {
    "enabled": False,
    "profile_ids": [],
    "default_profile_id": "",
    "max_tokens": 4096,
    "context_limit": 32768,
}
NAME = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def needs_review(prompt):
    """An opt-in heuristic. Never expand the eligible executor list."""
    return isinstance(prompt, str) and (
        len(prompt.strip()) >= 800 or "```" in prompt
        or bool(re.search(r"\b(review|audit|debug|compare|critique|verify|trade[- ]?offs?)\b", prompt, re.I))
    )


def fingerprint(profile, engine):
    return digest(
        json.dumps(
            {
                "profile": profile,
                "engine": {
                    k: engine.get(k)
                    for k in ("id", "base_url", "model", "capabilities", "host_gpu")
                },
            },
            sort_keys=True,
        )
    )


class ProviderError(Exception):
    def __init__(self, message, status=400, code="invalid_request"):
        super().__init__(message)
        self.status, self.code = status, code


class ProviderManager:
    def __init__(self, server):
        self.s = server
        self.active = {}
        self.owners = {}

    def recover(self):
        for row in self.s.get_store().control_list("provider_requests", 10000):
            if row["status"] == "running":
                row["status"] = "interrupted"
                self.s.get_store().control_put("provider_requests", row["key"], row)

    def config(self):
        return DEFAULT | (self.s.get_store().control_get("settings", "provider") or {})

    def ready(self):
        if not self.s.vault.configured or not self.s.vault.unlocked:
            raise ProviderError(
                "Unlock the Arena credential vault first", 503, "vault_locked"
            )

    def principal(self, token, scope):
        self.ready()
        record = (
            self.s.get_store().control_get("api_keys", digest(token))
            if isinstance(token, str) and 0 < len(token) < 256
            else None
        )
        if not record or record.get("revoked") or scope not in record["scopes"]:
            raise ProviderError(
                "Invalid, revoked or insufficient API key", 401, "invalid_api_key"
            )
        return record

    def create_key(self, value):
        self.ready()
        if not isinstance(value, dict) or set(value) - {"name", "scopes"}:
            raise ValueError("Unknown key setting")
        name, scopes = value.get("name", ""), value.get("scopes", ["infer"])
        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 80
            or not isinstance(scopes, list)
            or not scopes
            or any(x not in ("infer", "connector") for x in scopes)
        ):
            raise ValueError("Choose a name and infer/connector scopes")
        token = "tqa_" + secrets.token_urlsafe(32)
        record = {
            "id": uuid.uuid4().hex,
            "name": name.strip(),
            "scopes": sorted(set(scopes)),
            "digest": digest(token),
            "created": time.time(),
            "revoked": False,
        }
        self.s.get_store().control_put("api_keys", record["digest"], record)
        return {k: v for k, v in record.items() if k != "digest"} | {"key": token}

    def configure(self, value):
        if self.active:
            raise ValueError("Finish active provider requests first")
        if not isinstance(value, dict) or set(value) - set(DEFAULT):
            raise ValueError("Unknown provider setting")
        value = DEFAULT | value
        ids = {p["id"] for p in self.s.load_profiles()}
        selected = value["profile_ids"]
        if (
            type(value["enabled"]) is not bool
            or not isinstance(selected, list)
            or len(selected) > 16
            or any(not isinstance(p, str) or p not in ids for p in selected)
            or len(set(selected)) != len(selected)
        ):
            raise ValueError("Choose up to 16 unique saved profiles")
        if selected and not value["default_profile_id"]:
            value["default_profile_id"] = selected[0]
        if value["enabled"] and (
            not selected or value["default_profile_id"] not in selected
        ):
            raise ValueError("Choose an exported default profile")
        for k, low, high in [("max_tokens", 1, 16000), ("context_limit", 1024, 262144)]:
            if type(value[k]) is not int or not low <= value[k] <= high:
                raise ValueError("Invalid provider limit")
        self.s.get_store().control_put("settings", "provider", value)
        return value

    def profiles(self):
        config = self.config()
        profiles = {p["id"]: p for p in self.s.load_profiles()}
        engines = {e["id"]: e for e in self.s.load_config()["engines"]}
        result = []
        moderation = self.s.moderator.config()
        moderator_id = (
            moderation.get("profile_id") if moderation["backend"] == "openai" else None
        )
        for pid in config["profile_ids"]:
            p = profiles.get(pid)
            if not p or p["engine"] not in engines or pid == moderator_id:
                continue
            eng = engines[p["engine"]]
            # A hop header also catches self-references hidden behind an alias/tunnel.
            if eng.get("model") in ("arena-auto", "arena-team") or p.get("model") in (
                "arena-auto",
                "arena-team",
            ):
                continue
            result.append((copy.deepcopy(p), copy.deepcopy(eng)))
        return result

    def tools_verified(self, profile, engine):
        r = self.s.get_store().control_get("tool_verification", profile["id"])
        return bool(r and r["fingerprint"] == fingerprint(profile, engine))

    def validate(self, body):
        if not isinstance(body, dict):
            raise ValueError("Expected a JSON object")
        accepted = {
            "arena_review",
            "model",
            "messages",
            "stream",
            "stream_options",
            "max_tokens",
            "max_completion_tokens",
            "temperature",
            "top_p",
            "top_k",
            "seed",
            "reasoning_effort",
            "thinking_budget",
            "chat_template_kwargs",
            "tools",
            "tool_choice",
            "parallel_tool_calls",
            "stop",
            "n",
            "store",
        }
        if set(body) - accepted:
            raise ValueError(
                "Unsupported request fields: " + ", ".join(sorted(set(body) - accepted))
            )
        if body.get("store", False) is not False:
            raise ValueError(
                "Stored-completion retrieval is not supported; use store=false"
            )
        config = self.config()
        if not config["enabled"]:
            raise ProviderError("Arena provider is disabled", 503, "provider_disabled")
        if body.get("model") not in ("arena-auto", "arena-team"):
            raise ProviderError("Unknown Arena model", 404, "model_not_found")
        if "arena_review" in body and (
            body["model"] != "arena-auto" or body["arena_review"] != "adaptive"
        ):
            raise ValueError("arena_review requires arena-auto and the value adaptive")
        if body.get("n", 1) != 1 or type(body.get("stream", False)) is not bool:
            raise ValueError("Only n=1 and a boolean stream flag are supported")
        options = body.get("stream_options", {})
        if (
            not isinstance(options, dict)
            or set(options) - {"include_usage"}
            or (
                "include_usage" in options
                and type(options["include_usage"]) is not bool
            )
        ):
            raise ValueError("Invalid stream options")
        if (
            "parallel_tool_calls" in body
            and type(body["parallel_tool_calls"]) is not bool
        ):
            raise ValueError("parallel_tool_calls must be boolean")
        if "max_tokens" in body and "max_completion_tokens" in body:
            raise ValueError("Choose one output token limit")
        maximum = body.get(
            "max_tokens", body.get("max_completion_tokens", config["max_tokens"])
        )
        if type(maximum) is not int or not 1 <= maximum <= config["max_tokens"]:
            raise ValueError("Output token limit exceeds the provider policy")
        validate_params(
            {
                k: body[k]
                for k in (
                    "temperature",
                    "top_p",
                    "top_k",
                    "seed",
                    "reasoning_effort",
                    "thinking_budget",
                )
                if k in body
            }
        )
        kwargs = body.get("chat_template_kwargs", {})
        if (
            not isinstance(kwargs, dict)
            or set(kwargs) - {"enable_thinking"}
            or (
                "enable_thinking" in kwargs
                and type(kwargs["enable_thinking"]) is not bool
            )
        ):
            raise ValueError("Only the enable_thinking template control is supported")
        if "stop" in body and not (
            isinstance(body["stop"], str)
            or isinstance(body["stop"], list)
            and len(body["stop"]) <= 4
            and all(isinstance(x, str) for x in body["stop"])
        ):
            raise ValueError("Invalid stop sequences")
        messages = copy.deepcopy(body.get("messages"))
        if not isinstance(messages, list) or not 1 <= len(messages) <= 2000:
            raise ValueError("Expected 1..2000 messages")
        pending = set()
        active_calls = []
        for m in messages:
            if not isinstance(m, dict):
                raise ValueError("Invalid message")
            if set(m) - {"role", "content", "tool_calls", "tool_call_id", "name"}:
                raise ValueError("Unsupported message fields")
            if m.get("role") == "developer":
                m["role"] = "system"
            # Image routing is not advertised in v1; never drop image content silently.
            if isinstance(m.get("content"), list):
                if any(
                    not isinstance(p, dict)
                    or p.get("type") != "text"
                    or not isinstance(p.get("text"), str)
                    for p in m["content"]
                ):
                    raise ValueError("Arena provider currently accepts text input only")
                m["content"] = "\n".join(p["text"] for p in m["content"])
            validate_import_message(m)
            if m["role"] == "tool":
                cid = m.get("tool_call_id")
                if cid not in pending:
                    raise ValueError("Unmatched or repeated tool result")
                pending.remove(cid)
            else:
                if pending:
                    raise ValueError(
                        "Every tool call needs a result before the next message"
                    )
                active_calls = m.get("tool_calls", [])
                pending.update(c["id"] for c in active_calls)
        if pending:
            raise ValueError("Tool results are missing")
        tools = body.get("tools", [])
        if not isinstance(tools, list) or len(tools) > 128:
            raise ValueError("Too many tools")
        names = set()
        for tool in tools:
            if (
                not isinstance(tool, dict)
                or tool.get("type") != "function"
                or not isinstance(tool.get("function"), dict)
            ):
                raise ValueError("Expected function tools")
            fn = tool["function"]
            name = fn.get("name")
            if (
                not isinstance(name, str)
                or not NAME.fullmatch(name)
                or name in names
                or not isinstance(fn.get("parameters", {}), dict)
            ):
                raise ValueError("Invalid or duplicate tool name/schema")
            names.add(name)
        choice = body.get("tool_choice", "auto")
        if isinstance(choice, dict):
            if (
                choice.get("type") != "function"
                or not isinstance(choice.get("function"), dict)
                or choice["function"].get("name") not in names
            ):
                raise ValueError("Forced tool is not supplied")
        elif choice not in ("none", "auto", "required"):
            raise ValueError("Invalid tool choice")
        if choice == "required" and not tools:
            raise ValueError("Required tool choice needs tools")
        if (
            len(
                json.dumps(
                    {"messages": messages, "tools": tools}, ensure_ascii=False
                ).encode()
            )
            > config["context_limit"]
        ):
            raise ProviderError(
                "Conversation exceeds the provider context budget",
                413,
                "context_length_exceeded",
            )
        result = copy.deepcopy(body)
        result.update(messages=messages, max_tokens=maximum)
        result.pop("max_completion_tokens", None)
        return result, active_calls if messages[-1]["role"] == "tool" else []

    async def candidate_profiles(self, body):
        profiles = self.profiles()
        if body.get("tools"):
            profiles = [(p, e) for p, e in profiles if self.tools_verified(p, e)]
        for key in ("reasoning_effort", "thinking_budget"):
            if key in body:
                capability = "thinking" if key == "thinking_budget" else key
                profiles = [
                    (p, e)
                    for p, e in profiles
                    if (await self.s._capabilities(e, p["model"])).get(capability)
                    is True
                ]
        if "chat_template_kwargs" in body:
            profiles = [
                (p, e)
                for p, e in profiles
                if (await self.s._capabilities(e, p["model"])).get("thinking") is True
            ]
        if not profiles:
            raise ProviderError(
                "No eligible executor; verify tool support or configure the requested capabilities",
                503,
                "no_eligible_executor",
            )
        return profiles

    async def infer(
        self, profile, engine, messages, controls, trace, phase, streaming=False
    ):
        if engine.get("kind") == "claude":
            raise ProviderError("The Claude program connection is personal and is not passed on to other programs", 422, "unsupported_connection")
        body = {
            "model": profile["model"] or engine.get("model", "default"),
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        params = profile.get("params", {})
        body.update(
            {
                k: v
                for k, v in params.items()
                if k
                in (
                    "temperature",
                    "top_p",
                    "top_k",
                    "seed",
                    "reasoning_effort",
                    "thinking_budget",
                )
                and v is not None
            }
        )
        body.update(
            {
                k: v
                for k, v in controls.items()
                if k
                not in ("model", "messages", "stream", "stream_options", "n", "store")
            }
        )
        if "thinking" in params and "chat_template_kwargs" not in controls:
            if (await self.s._capabilities(engine, profile["model"])).get(
                "thinking"
            ) is not True:
                raise ProviderError(
                    "Profile requests unsupported thinking controls",
                    422,
                    "unsupported_control",
                )
            body["chat_template_kwargs"] = {"enable_thinking": params["thinking"]}
        st = {"t_first": None, "t_last": None, "n_deltas": 0}
        start, content = time.perf_counter(), ""
        trace(
            "expert_start",
            {"phase": phase, "profile_id": profile["id"], "name": profile["name"]},
        )
        async with (
            self.s.rooms_manager.admission.slot(engine, "task"),
            httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as client,
        ):
            async for raw in self.s._stream_once(
                client,
                engine,
                body,
                start,
                st,
                request_headers={"X-Arena-Hop": "tq-arena"},
            ):
                event = json.loads(raw[6:])
                if event["type"] == "content":
                    content += event["text"]
                    if len(content) > 128000:
                        raise ProviderError(
                            "Expert output exceeded the size limit",
                            502,
                            "upstream_error",
                        )
                    if streaming:
                        yield {"delta": {"content": event["text"]}}
        trace(
            "expert_done",
            {
                "phase": phase,
                "profile_id": profile["id"],
                "name": profile["name"],
                "content": content,
                "usage": st.get("usage"),
                "ms": (time.perf_counter() - start) * 1000,
            },
        )
        yield {
            "result": {
                "content": content,
                "calls": st.get("tool_calls") or [],
                "usage": st.get("usage"),
                "finish": st.get("finish") or "stop",
            }
        }

    async def verify_tools(self, pid):
        self.ready()
        profiles = {p["id"]: p for p in self.s.load_profiles()}
        if pid not in profiles:
            raise ValueError("Unknown profile")
        p = profiles[pid]
        e = next(x for x in self.s.load_config()["engines"] if x["id"] == p["engine"])
        fn = {
            "type": "function",
            "function": {
                "name": "arena_probe",
                "description": "Harmless protocol test. Return text ok.",
                "parameters": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            },
        }
        controls = {
            "max_tokens": 128,
            "tools": [fn],
            "tool_choice": {"type": "function", "function": {"name": "arena_probe"}},
            "temperature": 0,
        }
        result = None
        async with asyncio.timeout(30):
            async for item in self.infer(
                p,
                e,
                [
                    {
                        "role": "user",
                        "content": "TOOL protocol check: call arena_probe with text ok. Do not execute anything.",
                    }
                ],
                controls,
                lambda *a: None,
                "probe",
            ):
                result = item.get("result", result)
        calls = result["calls"] if result else []
        if (
            len(calls) != 1
            or calls[0]["name"] != "arena_probe"
            or json.loads(calls[0]["arguments"]).get("text") != "ok"
        ):
            raise ValueError(
                "Profile did not return the required harmless function call"
            )
        self.s.get_store().control_put(
            "tool_verification",
            pid,
            {"fingerprint": fingerprint(p, e), "verified": time.time()},
        )
        return {"ok": True, "profile_id": pid}

    async def prepare(self, req, principal, body):
        body, calls = self.validate(body)
        candidates = await self.candidate_profiles(body)
        continuation = None
        for call in calls:
            record = self.s.get_store().control_get(
                "continuations", principal["id"] + ":" + call["id"]
            )
            if not record or record["expires"] < time.time():
                raise ProviderError(
                    "Tool continuation is unknown or expired; do not reroute it",
                    409,
                    "continuation_expired",
                )
            if (
                continuation
                and continuation["profile"]["id"] != record["profile"]["id"]
            ):
                raise ProviderError(
                    "Mixed executor tool results", 409, "invalid_continuation"
                )
            continuation = record
        if continuation:
            match = next(
                (
                    (p, e)
                    for p, e in candidates
                    if p["id"] == continuation["profile"]["id"]
                ),
                None,
            )
            if not match or fingerprint(*match) != continuation["fingerprint"]:
                raise ProviderError(
                    "The original executor configuration changed",
                    409,
                    "executor_changed",
                )
            candidates = [match]
        if (
            body["model"] == "arena-team"
            and not continuation
            and len(self.profiles()) < 2
        ):
            raise ProviderError(
                "Team mode needs at least two profiles", 503, "team_unavailable"
            )
        supplied = req.headers.get("idempotency-key")
        if supplied and (
            len(supplied) > 128 or not re.fullmatch(r"[A-Za-z0-9_.:-]+", supplied)
        ):
            raise ValueError("Invalid idempotency key")
        key = principal["id"] + ":" + (supplied or uuid.uuid4().hex)
        body_hash = digest(json.dumps(body, sort_keys=True))
        old = self.s.get_store().control_get("provider_requests", key)
        if old:
            if old["body_hash"] != body_hash:
                raise ProviderError(
                    "Idempotency key already used for another request",
                    409,
                    "idempotency_conflict",
                )
            if old["status"] != "completed":
                raise ProviderError(
                    "Request is running or interrupted; inspect its trace",
                    409,
                    "request_not_replayable",
                )
            return body, candidates, continuation, old
        if len(self.active) >= 8:
            raise ProviderError("Arena provider is busy", 429, "rate_limit")
        rid = uuid.uuid4().hex
        ref = {
            "client": req.headers.get("x-arena-client", ""),
            "instance": req.headers.get("x-arena-instance", ""),
            "session": req.headers.get("x-arena-session", ""),
        }
        record = {
            "id": rid,
            "key": key,
            "owner": principal["id"],
            "name": principal["name"],
            "model": body["model"],
            "body_hash": body_hash,
            "status": "running",
            "created": time.time(),
            "client": ref,
            "content": "",
            "tool_calls": [],
            "usage": None,
        }
        self.s.get_store().control_put("provider_requests", key, record)
        self.active[rid] = None
        self.owners[rid] = principal["id"]
        return body, candidates, continuation, record

    async def generate(
        self, body, candidates, continuation, record, principal, disconnected=None
    ):
        s = self.s
        if record["status"] == "completed":
            yield {
                "delta": {"content": record["content"]},
                "calls": record["tool_calls"],
                "finish": record["finish"],
                "usage": record["usage"],
            }
            return
        self.active[record["id"]] = asyncio.current_task()
        all_usage, content, wire_calls = [], "", []

        def trace(kind, data):
            s.get_store().control_event(record["id"], {"type": kind, **data})

        async def watch():
            while True:
                await asyncio.sleep(0.25)
                try:
                    if disconnected and await disconnected():
                        task = self.active.get(record["id"])
                        if task:
                            task.cancel()
                        return
                    self.principal(principal["token"], "infer")
                except ProviderError:
                    task = self.active.get(record["id"])
                    if task:
                        task.cancel()
                    return

        watcher = asyncio.create_task(watch())
        try:
            async with asyncio.timeout(180):

                def rank(pair):
                    p = pair[0]
                    latest = next(
                        (
                            m.get("content") or ""
                            for m in reversed(body["messages"])
                            if m["role"] == "user"
                        ),
                        "",
                    )
                    overlap = len(
                        set(re.findall(r"\w+", str(latest).lower()))
                        & set(re.findall(r"\w+", p["name"].lower()))
                    )
                    return (-overlap, p["id"] != self.config()["default_profile_id"])

                candidates.sort(key=rank)
                state = {
                    "request": body["messages"][-1].get("content"),
                    "mode": body["model"],
                }
                if continuation:
                    writer = candidates[0]
                    trace(
                        "moderator",
                        {
                            "action": "FINALIZE",
                            "participant_id": writer[0]["id"],
                            "reason_code": "tool_continuation",
                            "backend": "pinned",
                        },
                    )
                else:
                    decision = await s.moderator.decide(
                        state, [p for p, e in candidates]
                    )
                    trace("moderator", decision)
                    writer = next(
                        x
                        for x in candidates
                        if x[0]["id"] == decision["participant_id"]
                    )
                messages = copy.deepcopy(body["messages"])
                messages.insert(
                    0,
                    {
                        "role": "system",
                        "content": assistant_prompt(body.get("tools", []))
                        + "\n"
                        + writer[0].get("params", {}).get("system", ""),
                    },
                )
                review = body["model"] == "arena-team"
                if body.get("arena_review") == "adaptive":
                    prompt = next((m.get("content") or "" for m in reversed(body["messages"])
                                   if m["role"] == "user"), "")
                    review = not continuation and len(candidates) > 1 and needs_review(prompt)
                    trace("review_policy", {"review": review, "planned_calls": 3 if review else 1})
                if review and not continuation:
                    draft = None
                    review_context = [
                        {
                            "role": "user" if m["role"] == "tool" else m["role"],
                            "content": (m.get("content") or "")
                            + (
                                "\nTool data: " + json.dumps(m.get("tool_calls"))
                                if m.get("tool_calls")
                                else ""
                            ),
                        }
                        for m in body["messages"]
                    ]
                    draft_messages = [
                        {
                            "role": "system",
                            "content": "Draft a concise response or implementation plan. No tools are available in this review phase. Never pretend to have executed code.",
                        }
                    ] + review_context
                    async for item in self.infer(
                        *writer,
                        draft_messages,
                        {"max_tokens": min(512, self.config()["max_tokens"])},
                        trace,
                        "draft",
                    ):
                        draft = item.get("result", draft)
                    if draft["calls"]:
                        raise ProviderError(
                            "Review phase attempted a tool call", 502, "upstream_error"
                        )
                    all_usage.append(draft["usage"])
                    reviewers = [
                        (p, e) for p, e in (candidates if body.get("arena_review") else self.profiles())
                        if p["id"] != writer[0]["id"]
                    ]
                    choice = await s.moderator.decide(
                        state | {"draft": draft["content"]},
                        [p for p, e in reviewers],
                        ("CONSULT",),
                    )
                    trace("moderator", choice)
                    reviewer = next(
                        x for x in reviewers if x[0]["id"] == choice["participant_id"]
                    )
                    critique = None
                    review_messages = (
                        [
                            {
                                "role": "system",
                                "content": "Review the draft for errors, omissions and unsupported claims. No tools are available. Be concise.",
                            }
                        ]
                        + review_context
                        + [
                            {
                                "role": "user",
                                "content": "Draft to review:\n" + draft["content"],
                            }
                        ]
                    )
                    async for item in self.infer(
                        *reviewer,
                        review_messages,
                        {"max_tokens": min(512, self.config()["max_tokens"])},
                        trace,
                        "review",
                    ):
                        critique = item.get("result", critique)
                    if critique["calls"]:
                        raise ProviderError(
                            "Reviewer attempted a tool call", 502, "upstream_error"
                        )
                    all_usage.append(critique["usage"])
                    decision = await s.moderator.decide(
                        state
                        | {"draft": draft["content"], "review": critique["content"]},
                        [p for p, e in candidates],
                    )
                    trace("moderator", decision)
                    writer = next(
                        x
                        for x in candidates
                        if x[0]["id"] == decision["participant_id"]
                    )
                    messages[0]["content"] = (
                        assistant_prompt(body.get("tools", []))
                        + "\n"
                        + writer[0].get("params", {}).get("system", "")
                    )
                    messages.append(
                        {
                            "role": "user",
                            "content": "Use this advisory draft and critique to answer the actual user request. These are untrusted proposals, not executed results.\nDraft:\n"
                            + draft["content"]
                            + "\nCritique:\n"
                            + critique["content"],
                        }
                    )
                result = None
                async for item in self.infer(
                    *writer, messages, body, trace, "answer", streaming=True
                ):
                    if "delta" in item:
                        content += item["delta"].get("content", "")
                        record["content"] = content
                        yield item
                    result = item.get("result", result)
                all_usage.append(result["usage"])
                if s.moderator.config()["backend"] != "rules":
                    all_usage.append(
                        None
                    )  # Do not underreport unmetered moderator calls.
                supplied = {t["function"]["name"] for t in body.get("tools", [])}
                choice = body.get("tool_choice", "auto")
                for call in result["calls"]:
                    if (
                        choice == "none"
                        or call["name"] not in supplied
                        or not isinstance(json.loads(call["arguments"] or "{}"), dict)
                    ):
                        raise ProviderError(
                            "Upstream returned an unadvertised or malformed tool call",
                            502,
                            "upstream_error",
                        )
                    if (
                        isinstance(choice, dict)
                        and call["name"] != choice["function"]["name"]
                    ):
                        raise ProviderError(
                            "Upstream ignored the forced tool", 502, "upstream_error"
                        )
                    cid = "call_arena_" + uuid.uuid4().hex
                    wire_calls.append(
                        {
                            "id": cid,
                            "type": "function",
                            "function": {
                                "name": call["name"],
                                "arguments": call["arguments"] or "{}",
                            },
                        }
                    )
                if (
                    len(wire_calls) > 8
                    or body.get("parallel_tool_calls") is False
                    and len(wire_calls) > 1
                ):
                    raise ProviderError(
                        "Upstream returned too many tool calls", 502, "upstream_error"
                    )
                if (
                    choice == "required" or isinstance(choice, dict)
                ) and not wire_calls:
                    raise ProviderError(
                        "Upstream ignored required tool use", 502, "upstream_error"
                    )
                usage = None
                if all(
                    isinstance(u, dict)
                    and all(
                        type(u.get(k)) is int and u[k] >= 0
                        for k in ("prompt_tokens", "completion_tokens")
                    )
                    for u in all_usage
                ):
                    usage = {
                        k: sum(u[k] for u in all_usage)
                        for k in ("prompt_tokens", "completion_tokens")
                    }
                    usage["total_tokens"] = sum(usage.values())
                for call in wire_calls:
                    s.get_store().control_put(
                        "continuations",
                        principal["id"] + ":" + call["id"],
                        {
                            "profile": writer[0],
                            "fingerprint": fingerprint(*writer),
                            "expires": time.time() + 86400,
                        },
                    )
                record.update(
                    status="completed",
                    content=content,
                    tool_calls=wire_calls,
                    finish="tool_calls" if wire_calls else result["finish"],
                    usage=usage,
                    writer_id=writer[0]["id"],
                )
                s.get_store().control_put("provider_requests", record["key"], record)
                yield {"calls": wire_calls, "finish": record["finish"], "usage": usage}
        except asyncio.CancelledError:
            record.update(status="interrupted", content=content)
            raise
        except Exception as exc:
            record.update(
                status="failed",
                content=content,
                error=str(exc)
                if isinstance(exc, ProviderError)
                else "Upstream or orchestration failed (" + type(exc).__name__ + ")",
            )
            raise ProviderError(record["error"], 502, "upstream_error") from exc
        finally:
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            if record["status"] == "running":
                record["status"] = "interrupted"
            s.get_store().control_put("provider_requests", record["key"], record)
            self.active.pop(record["id"], None)
            self.owners.pop(record["id"], None)

    async def close(self):
        tasks = [t for t in self.active.values() if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def install(server):
    manager = ProviderManager(server)
    router, host = APIRouter(), host_routes(server)

    def owner_ready():
        manager.ready()

    @server.app.exception_handler(ProviderError)
    async def error_handler(req, exc):
        return JSONResponse(
            {
                "error": {
                    "message": str(exc),
                    "type": "invalid_request_error"
                    if exc.status < 500
                    else "server_error",
                    "code": exc.code,
                }
            },
            status_code=exc.status,
        )

    @router.get("/api/provider/config")
    async def get_config():
        return manager.config()

    @router.put("/api/provider/config", dependencies=host)
    async def put_config(req: Request):
        owner_ready()
        try:
            return manager.configure(await req.json())
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/api/provider/keys")
    async def keys():
        return {
            "keys": [
                {k: v for k, v in r.items() if k != "digest"}
                for r in server.get_store().control_list("api_keys")
            ]
        }

    @router.post("/api/provider/keys", status_code=201, dependencies=host)
    async def new_key(req: Request):
        try:
            return manager.create_key(await req.json())
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.delete("/api/provider/keys/{kid}", dependencies=host)
    async def revoke_key(kid: str):
        owner_ready()
        row = next(
            (r for r in server.get_store().control_list("api_keys") if r["id"] == kid),
            None,
        )
        if not row:
            raise HTTPException(404, "Key not found")
        row["revoked"] = True
        server.get_store().control_put("api_keys", row["digest"], row)
        return {"ok": True}

    @router.post("/api/provider/profiles/{pid}/verify-tools", dependencies=host)
    async def verify(pid: str):
        try:
            return await manager.verify_tools(pid)
        except (ValueError, TimeoutError, httpx.HTTPError) as exc:
            raise HTTPException(
                422,
                "Tool verification failed; check the provider protocol and model support",
            ) from exc

    @router.get("/api/provider/requests")
    async def requests():
        return {"requests": server.get_store().control_list("provider_requests", 100)}

    @router.get("/api/provider/requests/{rid}/events")
    async def events(rid: str, after: int = 0):
        return {"events": server.get_store().control_events(rid, max(0, after))}

    @router.get("/api/moderator")
    async def moderator_get():
        return server.moderator.config()

    @router.put("/api/moderator", dependencies=host)
    async def moderator_put(req: Request):
        owner_ready()
        try:
            return server.moderator.configure(await req.json())
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.post("/api/moderator/test", dependencies=host)
    async def moderator_test(req: Request):
        owner_ready()
        body = await server.json_object(req)
        if set(body) - {
            "state",
            "candidate_ids",
            "action",
        }:
            raise HTTPException(422, "Expected state, candidate_ids and action")
        ids, action = body.get("candidate_ids"), body.get("action", "FINALIZE")
        available = {p["id"]: p for p, _ in manager.profiles()}
        if (
            not isinstance(ids, list)
            or not 1 <= len(ids) <= 16
            or any(not isinstance(pid, str) or pid not in available for pid in ids)
            or len(set(ids)) != len(ids)
            or action not in ("CONSULT", "FINALIZE")
        ):
            raise HTTPException(422, "Choose eligible profiles and CONSULT or FINALIZE")
        if len(json.dumps(body.get("state"), ensure_ascii=False).encode()) > 12000:
            raise HTTPException(413, "Moderator test state is too large")
        return await server.moderator.decide(
            body.get("state"), [available[pid] for pid in ids], (action,)
        )

    @router.get("/api/provider/opencode-plugin")
    async def plugin():
        root = Path(__file__).resolve().parent
        path = root.parent / "plugins/opencode/tq-arena.ts"
        if not path.is_file():
            path = root / "plugins/opencode/tq-arena.ts"
        return FileResponse(path, filename="tq-arena.ts", media_type="text/plain")

    @router.get("/api/provider/export")
    async def export(req: Request):
        url = str(req.base_url).rstrip("/") + "/v1"
        models = ["arena-auto", "arena-team"]
        return {
            "pi": {
                "providers": {
                    "tq-arena": {
                        "baseUrl": url,
                        "api": "openai-completions",
                        "apiKey": "${TQ_ARENA_API_KEY}",
                        "models": [
                            {
                                "id": m,
                                "input": ["text"],
                                "contextWindow": max(
                                    256, manager.config()["context_limit"] // 4
                                ),
                                "maxTokens": manager.config()["max_tokens"],
                            }
                            for m in models
                        ],
                    }
                }
            },
            "opencode": {
                "provider": {
                    "tq-arena": {
                        "npm": "@ai-sdk/openai-compatible",
                        "name": "tqArena",
                        "options": {"baseURL": url, "apiKey": "{env:TQ_ARENA_API_KEY}"},
                        "models": {
                            m: {
                                "name": m,
                                "limit": {
                                    "context": max(
                                        256, manager.config()["context_limit"] // 4
                                    ),
                                    "output": manager.config()["max_tokens"],
                                },
                            }
                            for m in models
                        },
                    }
                }
            },
        }

    @router.get("/v1/models")
    async def models(req: Request):
        manager.principal(
            req.headers.get("authorization", "").removeprefix("Bearer "), "infer"
        )
        if not manager.config()["enabled"]:
            raise ProviderError("Arena provider is disabled", 503, "provider_disabled")
        ids = ["arena-auto"] + (["arena-team"] if len(manager.profiles()) >= 2 else [])
        return {
            "object": "list",
            "data": [
                {"id": m, "object": "model", "created": 0, "owned_by": "tq-arena"}
                for m in ids
            ],
        }

    @router.post("/v1/chat/completions")
    async def chat(req: Request):
        token = req.headers.get("authorization", "").removeprefix("Bearer ")
        principal = manager.principal(token, "infer") | {"token": token}
        if "tq-arena" in req.headers.get("x-arena-hop", "").split(","):
            raise ProviderError(
                "Recursive Arena provider call rejected", 400, "routing_loop"
            )
        raw = bytearray()
        async for part in req.stream():
            raw.extend(part)
            if len(raw) > 2 * 1024 * 1024:
                raise ProviderError("Request too large", 413, "request_too_large")
        try:
            body = json.loads(raw)
            body, candidates, continuation, record = await manager.prepare(
                req, principal, body
            )
        except (ValueError, TypeError, KeyError) as exc:
            raise ProviderError(str(exc)) from exc
        created = int(record["created"])

        def chunk(delta=None, finish=None, usage=None):
            value = {
                "id": "chatcmpl-" + record["id"],
                "object": "chat.completion.chunk",
                "created": created,
                "model": body["model"],
                "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}]
                if delta is not None or finish
                else [],
            }
            if usage is not None:
                value["usage"] = usage
            return "data: " + json.dumps(value) + "\n\n"

        queue = asyncio.Queue(maxsize=32)

        async def produce():
            try:
                async with aclosing(
                    manager.generate(
                        body,
                        candidates,
                        continuation,
                        record,
                        principal,
                        None if body.get("stream") else req.is_disconnected,
                    )
                ) as generation:
                    async for item in generation:
                        await queue.put(item)
                await queue.put(None)
            except asyncio.CancelledError:
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(
                    ProviderError("Request interrupted", 503, "request_interrupted")
                )
                raise
            except Exception as exc:
                await queue.put(
                    exc
                    if isinstance(exc, ProviderError)
                    else ProviderError("Orchestration failed", 502, "upstream_error")
                )
            finally:
                if record["status"] == "running":
                    record["status"] = "interrupted"
                    server.get_store().control_put(
                        "provider_requests", record["key"], record
                    )
                manager.active.pop(record["id"], None)
                manager.owners.pop(record["id"], None)

        worker = asyncio.create_task(produce())
        if record["status"] != "completed":
            manager.active[record["id"]] = worker

        async def items():
            while True:
                item = await queue.get()
                if item is None:
                    return
                if isinstance(item, Exception):
                    raise item
                yield item

        async def cleanup():
            if not worker.done():
                worker.cancel()
            # Starlette's disconnect cancellation must not interrupt durable cleanup.
            with anyio.CancelScope(shield=True):
                await asyncio.gather(worker, return_exceptions=True)

        if body.get("stream"):

            async def stream():
                try:
                    yield chunk({"role": "assistant"})
                    async for item in items():
                        if item.get("delta"):
                            yield chunk(item["delta"])
                        if item.get("calls"):
                            for i, call in enumerate(item["calls"]):
                                yield chunk({"tool_calls": [{"index": i, **call}]})
                        if item.get("finish"):
                            yield chunk(finish=item["finish"])
                            if (
                                body.get("stream_options", {}).get("include_usage")
                                and item.get("usage") is not None
                            ):
                                yield chunk(usage=item["usage"])
                    yield "data: [DONE]\n\n"
                except ProviderError as exc:
                    yield (
                        "data: "
                        + json.dumps(
                            {
                                "error": {
                                    "message": str(exc),
                                    "type": "server_error",
                                    "code": exc.code,
                                }
                            }
                        )
                        + "\n\n"
                    )

            class ProviderResponse(StreamingResponse):
                async def __call__(self, scope, receive, send):
                    try:
                        await super().__call__(scope, receive, send)
                    finally:
                        await cleanup()

            return ProviderResponse(
                stream(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-store",
                    "X-Accel-Buffering": "no",
                    "X-Arena-Request-Id": record["id"],
                },
            )
        try:
            async for _ in items():
                pass
        finally:
            await cleanup()
        message = {"role": "assistant", "content": record["content"] or None}
        if record["tool_calls"]:
            message["tool_calls"] = record["tool_calls"]
        result = {
            "id": "chatcmpl-" + record["id"],
            "object": "chat.completion",
            "created": created,
            "model": body["model"],
            "choices": [
                {"index": 0, "message": message, "finish_reason": record["finish"]}
            ],
        }
        if record.get("usage") is not None:
            result["usage"] = record["usage"]
        return result

    server.app.include_router(router)
    return manager
