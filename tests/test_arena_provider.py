"""Provider contracts over real HTTP; tools are returned to the caller."""

import json
import os
import time
from pathlib import Path

import httpx
import pytest
from websockets.sync.client import connect

PASSWORD = "provider-fixture-password-2026"


@pytest.fixture
def configured(arena):
    with httpx.Client(base_url=arena.url, timeout=20) as owner:
        r = owner.post(
            "/api/auth/setup", json={"username": "owner", "password": PASSWORD}
        )
        assert r.status_code == 200, r.text
        owner.headers["X-Arena-CSRF"] = r.json()["csrf"]
        profiles = []
        for name in ("Code expert", "Reviewer"):
            r = owner.post(
                "/api/profiles",
                json={
                    "engine": "fixture",
                    "model": "fixture-model",
                    "name": name,
                    "params": {"temperature": 0.3},
                },
            )
            assert r.status_code == 201, r.text
            profiles.append(r.json())
        config = {
            "enabled": True,
            "profile_ids": [p["id"] for p in profiles],
            "default_profile_id": profiles[0]["id"],
        }
        r = owner.put("/api/provider/config", json=config)
        assert r.status_code == 200, r.text
        key = owner.post(
            "/api/provider/keys",
            json={"name": "client", "scopes": ["infer", "connector"]},
        ).json()
        with httpx.Client(
            base_url=arena.url,
            headers={"Authorization": "Bearer " + key["key"]},
            timeout=20,
        ) as caller:
            yield owner, caller, profiles, key


def body(**kw):
    return {
        "model": "arena-auto",
        "messages": [{"role": "user", "content": "hello"}],
        **kw,
    }


def test_auth_models_team_and_idempotency(arena, engine, configured):
    owner, caller, profiles, key = configured
    assert httpx.get(arena.url + "/v1/models").status_code == 401
    assert [r["id"] for r in caller.get("/v1/models").json()["data"]] == [
        "arena-auto",
        "arena-team",
    ]
    r = caller.post(
        "/v1/chat/completions",
        json=body(model="arena-team"),
        headers={"Idempotency-Key": "team-one"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["usage"]["completion_tokens"] == 72
    count = len(engine.requests)
    assert count == 3
    replay = caller.post(
        "/v1/chat/completions",
        json=body(model="arena-team"),
        headers={"Idempotency-Key": "team-one"},
    )
    assert replay.json() == r.json()
    assert len(engine.requests) == count
    assert (
        caller.post(
            "/v1/chat/completions", json=body(), headers={"Idempotency-Key": "team-one"}
        ).status_code
        == 409
    )
    records = owner.get("/api/provider/requests").json()["requests"]
    events = owner.get("/api/provider/requests/" + records[0]["id"] + "/events").json()[
        "events"
    ]
    assert [e["phase"] for e in events if e["type"] == "expert_done"] == [
        "draft",
        "review",
        "answer",
    ]
    assert "fixture-secret" not in json.dumps(events)
    assert key["key"] not in json.dumps(owner.get("/api/provider/keys").json())
    assert owner.delete("/api/provider/keys/" + key["id"]).status_code == 200
    assert caller.get("/v1/models").status_code == 401


def test_tool_probe_handoff_sticky_restart(arena, engine, configured):
    owner, caller, profiles, key = configured
    tools = [
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                },
            },
        }
    ]
    request = body(
        messages=[{"role": "user", "content": "TOOL STRICT_WIRE"}], tools=tools
    )
    assert caller.post("/v1/chat/completions", json=request).status_code == 503
    assert (
        owner.post(
            "/api/provider/profiles/" + profiles[0]["id"] + "/verify-tools"
        ).status_code
        == 200
    )
    r = caller.post("/v1/chat/completions", json=request)
    assert r.status_code == 200, r.text
    message = r.json()["choices"][0]["message"]
    assert message["tool_calls"][0]["id"].startswith("call_arena_")
    assert engine.requests[-1]["body"]["tools"] == tools
    assert len(engine.requests) == 2  # probe + writer; Arena never executes read_file.
    continuation = {
        **request,
        "messages": request["messages"]
        + [
            message,
            {
                "role": "tool",
                "tool_call_id": message["tool_calls"][0]["id"],
                "content": "file contents",
            },
        ],
    }
    arena.restart()
    assert (
        caller.post("/v1/chat/completions", json=continuation).status_code == 503
    )  # locked restart
    login = owner.post(
        "/api/auth/login", json={"username": "owner", "password": PASSWORD}
    )
    owner.headers["X-Arena-CSRF"] = login.json()["csrf"]
    r = caller.post("/v1/chat/completions", json=continuation)
    assert r.status_code == 200, r.text
    assert r.json()["choices"][0]["finish_reason"] == "stop"
    other = owner.post("/api/provider/keys", json={"name": "other"}).json()
    assert (
        caller.post(
            "/v1/chat/completions",
            json=continuation,
            headers={"Authorization": "Bearer " + other["key"]},
        ).status_code
        == 409
    )
    p = profiles[0]
    p["name"] = "changed"
    assert owner.put("/api/profiles/" + p["id"], json=p).status_code == 200
    assert caller.post("/v1/chat/completions", json=continuation).status_code == 503


def test_stream_validation_and_global_moderator(arena, engine, configured):
    owner, caller, profiles, key = configured
    for fields in (
        {"n": 2},
        {"response_format": {}},
        {"max_tokens": 999999},
        {
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "image_url", "image_url": {"url": "bad"}}],
                }
            ]
        },
    ):
        assert (
            caller.post("/v1/chat/completions", json=body(**fields)).status_code == 400
        )
    r = caller.post(
        "/v1/chat/completions",
        json=body(
            stream=True,
            stream_options={"include_usage": True},
            reasoning_effort="medium",
        ),
    )
    assert r.status_code == 200, r.text
    chunks = [
        json.loads(s[6:])
        for s in r.text.splitlines()
        if s.startswith("data: ") and s != "data: [DONE]"
    ]
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    assert chunks[-1]["usage"]["total_tokens"] == 64
    assert engine.requests[-1]["body"]["reasoning_effort"] == "medium"
    assert (
        caller.post(
            "/v1/chat/completions", json=body(), headers={"X-Arena-Hop": "tq-arena"}
        ).status_code
        == 400
    )
    # A local decision profile is excluded from answer writers; invalid JSON falls back to rules.
    assert (
        owner.put(
            "/api/moderator",
            json={"backend": "openai", "profile_id": profiles[1]["id"]},
        ).status_code
        == 200
    )
    r = caller.post("/v1/chat/completions", json=body())
    assert r.status_code == 200, r.text
    assert "usage" not in r.json()  # moderator usage unknown, do not underreport it.
    rows = owner.get("/api/provider/requests").json()["requests"]
    events = owner.get("/api/provider/requests/" + rows[0]["id"] + "/events").json()[
        "events"
    ]
    assert next(e for e in events if e["type"] == "moderator")["fallback"] is True


def test_connector_watch_queue_stop_and_reconnect(arena, configured):
    owner, caller, profiles, key = configured
    url = arena.url.replace("http", "ws") + "/api/connectors/ws"
    hello = {
        "type": "hello",
        "key": key["key"],
        "client": "opencode",
        "instance": "test-instance",
        "host": "fixture",
    }
    snap = {
        "type": "snapshot",
        "sessions": [
            {
                "id": "session-native",
                "title": "Working session",
                "project": "/fixture",
                "status": "busy",
                "messages": [{"role": "assistant", "content": "**Hello**"}],
                "changes": [{"file": "notes.md", "before": "Before", "after": "After"}],
            }
        ],
    }
    with connect(url) as ws:
        ws.send(json.dumps(hello))
        assert json.loads(ws.recv())["type"] == "welcome"
        ws.send(json.dumps(snap))
        for _ in range(50):
            rows = owner.get("/api/client-sessions").json()["sessions"]
            if rows:
                break
            time.sleep(0.02)
        sid = rows[0]["id"]
        assert "changes" not in rows[0]
        detail = owner.get("/api/client-sessions/" + sid).json()
        assert detail["messages"][0]["content"] == "**Hello**"
        assert "+After" in detail["changes"][0]["patch"]
        assert arena.get("/api/client-sessions/" + sid).status_code == 401
        cmd = owner.post(
            "/api/client-sessions/" + sid + "/commands",
            json={"action": "send", "text": "follow up"},
        ).json()
        assert cmd["status"] == "queued"
        snap["sessions"][0]["status"] = "idle"
        ws.send(json.dumps(snap))
        delivered = json.loads(ws.recv(timeout=3))
        assert delivered["id"] == cmd["id"]
        ws.send(json.dumps({"type": "ack", "id": cmd["id"], "ok": True}))
        stop = owner.post(
            "/api/client-sessions/" + sid + "/commands", json={"action": "stop"}
        ).json()
        assert json.loads(ws.recv(timeout=3))["action"] == "stop"
        # Close without ACK. Reconnect must never resend an uncertain command.
    for _ in range(50):
        row = owner.get("/api/client-sessions/" + sid).json()
        if not row["connected"]:
            break
        time.sleep(0.02)
    assert not row["connected"]
    assert (
        next(c for c in row["commands"] if c["id"] == stop["id"])["status"]
        == "unconfirmed"
    )
    assert (
        owner.post(
            "/api/client-sessions/" + sid + "/commands",
            json={"action": "send", "text": "no"},
        ).status_code
        == 409
    )
    with connect(url) as ws:
        ws.send(json.dumps(hello))
        assert json.loads(ws.recv())["type"] == "welcome"
        ws.send(json.dumps(snap))
        ws.send(json.dumps({"type": "ping"}))
        assert json.loads(ws.recv())["type"] == "pong"
        assert owner.get("/api/client-sessions").json()["sessions"][0]["id"] == sid


def test_revocation_cancels_inflight_and_releases_budget(arena, configured):
    owner, caller, profiles, key = configured
    with caller.stream(
        "POST",
        "/v1/chat/completions",
        json=body(
            stream=True,
            messages=[{"role": "user", "content": "SLOW " + ("long " * 100)}],
        ),
    ) as response:
        assert response.status_code == 200
        lines = response.iter_lines()
        assert next(line for line in lines if line.startswith("data: "))
        rid = response.headers["x-arena-request-id"]
        assert owner.put("/api/moderator", json={"backend": "rules"}).status_code == 422
        assert owner.delete("/api/provider/keys/" + key["id"]).status_code == 200
    for _ in range(50):
        rows = owner.get("/api/provider/requests").json()["requests"]
        row = next(r for r in rows if r["id"] == rid)
        if row["status"] != "running":
            break
        time.sleep(0.05)
    assert row["status"] == "interrupted"
    assert owner.put("/api/moderator", json={"backend": "rules"}).status_code == 200


def test_connector_scope_and_origin_are_enforced(arena, configured):
    owner, caller, profiles, key = configured
    token = owner.post("/api/provider/keys", json={"name": "infer only"}).json()["key"]
    url = arena.url.replace("http", "ws") + "/api/connectors/ws"
    with connect(url) as ws:
        ws.send(
            json.dumps(
                {
                    "type": "hello",
                    "key": token,
                    "client": "opencode",
                    "instance": "forbidden",
                }
            )
        )
        from websockets.exceptions import ConnectionClosed

        with pytest.raises(ConnectionClosed):
            ws.recv(timeout=3)
    token = owner.post(
        "/api/provider/keys", json={"name": "connector only", "scopes": ["connector"]}
    ).json()["key"]
    assert (
        caller.get(
            "/v1/models", headers={"Authorization": "Bearer " + token}
        ).status_code
        == 401
    )
    from websockets.exceptions import InvalidStatus

    with pytest.raises(InvalidStatus):
        with connect(url, origin="https://attacker.invalid"):
            pass
    assert owner.get("/api/client-sessions").json() == {"sessions": []}


def test_moderator_strictness_and_timeout(tmp_path):
    import asyncio
    from types import SimpleNamespace
    from tq_arena.store import DuckDBStore
    from tq_arena.moderator import Moderator

    store = DuckDBStore(tmp_path / "moderator.db")
    server = SimpleNamespace(get_store=lambda: store)
    mod = Moderator(server)
    candidates = [{"id": "a", "name": "Code"}]
    valid = {"action": "FINALIZE", "participant_id": "a", "reason_code": "ready"}
    assert mod.parse(valid, candidates, ("FINALIZE",)) == valid
    for bad in (
        valid | {"participant_id": "outsider"},
        valid | {"answer": "secret"},
        valid | {"action": "CONSULT"},
        valid | {"reason_code": "arbitrary free text"},
    ):
        with pytest.raises(ValueError):
            mod.parse(bad, candidates, ("FINALIZE",))
    store.control_put(
        "settings", "moderator", {"backend": "openai", "profile_id": "absent"}
    )

    async def local(*args):
        await asyncio.sleep(30)

    mod.local = local
    start = time.perf_counter()
    result = asyncio.run(mod.decide({}, candidates))
    assert result["fallback"] and result["participant_id"] == "a"
    assert time.perf_counter() - start < 2.5 and mod.active == 0
    store.close()


def test_shared_model_moderator_routes_room_and_provider(arena, configured):
    owner, caller, profiles, key = configured
    moderator = owner.post(
        "/api/profiles",
        json={"name": "Decision only", "engine": "fixture", "model": "moderator-valid"},
    ).json()
    assert (
        owner.put(
            "/api/moderator", json={"backend": "openai", "profile_id": moderator["id"]}
        ).status_code
        == 200
    )
    r = caller.post("/v1/chat/completions", json=body())
    assert r.status_code == 200, r.text
    row = owner.get("/api/provider/requests").json()["requests"][0]
    assert row["writer_id"] == profiles[1]["id"]
    trace = owner.get("/api/provider/requests/" + row["id"] + "/events").json()[
        "events"
    ]
    assert next(e for e in trace if e["type"] == "moderator")["fallback"] is False
    room = owner.post("/api/rooms", json={}).json()
    rid = room["id"]
    for slug, p in zip(("alpha", "beta"), profiles):
        assert (
            owner.post(
                "/api/rooms/" + rid + "/participants",
                json={"slug": slug, "profile_id": p["id"]},
            ).status_code
            == 200
        )
    assert (
        owner.patch(
            "/api/rooms/" + rid + "/settings", json={"reply_limit": 0}
        ).status_code
        == 200
    )

    def send(text, expected):
        assert (
            owner.post(
                "/api/rooms/" + rid + "/messages", json={"content": text}
            ).status_code
            == 202
        )
        for _ in range(100):
            value = owner.get("/api/rooms/" + rid).json()
            if not value["running"]:
                break
            time.sleep(0.02)
        assert value["messages"][-1]["author"] == expected

    send("A question without tags", "beta")
    send("@alpha answer this", "alpha")


def test_profile_thinking_preserved_and_client_can_override(arena, configured, engine):
    owner, caller, profiles, key = configured
    p = profiles[0]
    p["params"].update(thinking=False, reasoning_effort="medium")
    assert owner.put("/api/profiles/" + p["id"], json=p).status_code == 200
    assert caller.post("/v1/chat/completions", json=body()).status_code == 200
    assert engine.requests[-1]["body"]["chat_template_kwargs"] == {
        "enable_thinking": False
    }
    assert engine.requests[-1]["body"]["reasoning_effort"] == "medium"
    assert (
        caller.post(
            "/v1/chat/completions",
            json=body(
                chat_template_kwargs={"enable_thinking": True}, reasoning_effort="low"
            ),
        ).status_code
        == 200
    )
    assert engine.requests[-1]["body"]["chat_template_kwargs"] == {
        "enable_thinking": True
    }
    assert engine.requests[-1]["body"]["reasoning_effort"] == "low"
    assert (
        owner.post(
            "/api/moderator/test", json={"state": "bad", "candidate_ids": ["outsider"]}
        ).status_code
        == 422
    )
    assert (
        owner.post(
            "/api/moderator/test",
            json={"state": "question", "candidate_ids": [p["id"]]},
        ).status_code
        == 200
    )


@pytest.fixture
def review_session(arena, configured):
    owner, caller, _, key = configured
    url = arena.url.replace("http", "ws") + "/api/connectors/ws"
    with connect(url) as ws:
        ws.send(json.dumps({"type": "hello", "key": key["key"], "client": "opencode", "instance": "task-review"}))
        assert json.loads(ws.recv())["type"] == "welcome"
        ws.send(json.dumps({"type": "snapshot", "sessions": [
            {"id": "session-other", "title": "Unrelated session", "status": "idle"},
            {"id": "session-review", "title": "Review session", "status": "idle",
             "changes": [{"file": "app.py", "before": "name = 'old'", "after": "name = '<script>'"}]},
        ]}))
        for _ in range(50):
            rows = owner.get("/api/client-sessions").json()["sessions"]
            if len(rows) == 2:
                break
            time.sleep(0.02)
        assert len(rows) == 2 and all("changes" not in row for row in rows)
        session_id = next(row["id"] for row in rows if row["title"] == "Review session")
        task = owner.post("/api/rooms", json={"settings": {"reply_limit": 0}}).json()["id"]
        assert owner.put(f"/api/rooms/{task}/task", json={"title": "Review the changes", "commit": "deadbeef"}).status_code == 200
        agent = owner.post("/api/loom/agents", json={"name": "review-fixture"}).json()
        headers = {"Authorization": "Bearer " + agent["key"]}
        assert httpx.post(arena.url + "/agent/v1/claim_task", json={"task_id": task}, headers=headers, trust_env=False).status_code == 200
        gate = {"task_id": task, "passed": True, "summary": "Test suite passed", "numbers": {"passed": 3}}
        assert httpx.post(arena.url + "/agent/v1/report_gate", json=gate, headers=headers, trust_env=False).status_code == 200
        yield owner, caller, session_id, task, ws


def test_review_diff_is_available_only_on_an_owner_linked_task(review_session):
    owner, caller, sid, task, _ = review_session
    endpoint = f"/api/rooms/{task}/task/changes"
    assert caller.get(endpoint).status_code == 401
    assert caller.put(endpoint, json={"session_id": sid}).status_code == 401
    assert owner.get(endpoint).json()["changes"] is None
    assert owner.put(endpoint, json={"session_id": "0" * 64}).status_code == 404
    result = owner.put(endpoint, json={"session_id": sid})
    assert result.status_code == 200, result.text
    value = result.json()
    assert value["commit"] == "deadbeef"
    assert value["gate_report"]["numbers"] == {"passed": 3}
    assert value["changes"][0]["path"] == "app.py"
    assert "+name = '<script>'" in value["changes"][0]["patch"]
    assert owner.get(endpoint).json()["session_id"] == sid
    assert owner.put(endpoint, json={"session_id": None}).json()["changes"] is None


@pytest.mark.e2e
@pytest.mark.critical
def test_mobile_task_links_and_controls_only_its_ide_session(page, arena, review_session):
    from playwright.sync_api import expect

    owner, _, sid, task, ws = review_session
    page.context.add_cookies([{"name": "arena_session", "value": owner.cookies["arena_session"], "url": arena.url}])
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(arena.url + "/?task=" + task)
    frame = page.frame_locator("#loomFrame")
    frame.get_by_role("button", name="Coding session", exact=True).click()
    dialog = frame.get_by_role("dialog", name="Coding session", exact=True)
    controls = dialog.get_by_role("button", name="Open the session")
    expect(controls).to_be_disabled()
    dialog.get_by_role("combobox", name="OpenCode session").select_option(sid)
    dialog.get_by_text("app.py", exact=True).click()
    expect(dialog.locator("pre").filter(has_text="+++ b/app.py")).to_contain_text("+name = '<script>'")
    expect(dialog.locator("pre script")).to_have_count(0)
    expect(dialog.get_by_text("deadbeef", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Passed. Test suite passed", exact=True)).to_be_visible()
    dialog.get_by_role("button", name="Close", exact=True).click()
    frame.get_by_role("button", name="Coding session", exact=True).click()
    expect(dialog.get_by_role("combobox", name="OpenCode session")).to_have_value(sid)
    controls.click()
    expect(dialog).not_to_be_visible()
    client = page.locator("#clientPanel")
    expect(client).to_be_visible()
    expect(client.get_by_role("heading", name="Coding session of this task")).to_be_visible()
    expect(client.locator("#clientSession")).to_have_value(sid)
    expect(client.locator("#clientSession")).to_be_disabled()
    expect(client.locator("#clientSession option")).to_have_text(["Review session"])
    client.locator("#clientFollowup").fill("Review the attached change")
    client.locator("#clientSend").click()
    command = json.loads(ws.recv(timeout=5))
    assert (command["action"], command["session_id"], command["text"]) == (
        "send", "session-review", "Review the attached change",
    )
    ws.send(json.dumps({"type": "ack", "id": command["id"], "ok": True}))
    expect(client.locator("#clientCommands")).to_contain_text("send: acknowledged")

    ws.send(json.dumps({"type": "snapshot", "sessions": [
        {"id": "session-review", "title": "Review session", "status": "permission"},
        {"id": "session-other", "title": "Unrelated session", "status": "idle"},
    ]}))
    expect(client.locator("#clientState")).to_contain_text("Needs your approval in the coding tool")
    if evidence_dir := os.environ.get("ARENA_E2E_OUT"):
        screenshot = Path(evidence_dir) / "task-ide-controls-mobile.png"
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        client.screenshot(path=screenshot)
    client.locator("#clientStop").click()
    command = json.loads(ws.recv(timeout=5))
    assert (command["action"], command["session_id"]) == ("stop", "session-review")
    ws.send(json.dumps({"type": "ack", "id": command["id"], "ok": True}))
    expect(client.locator("#clientCommands")).to_contain_text("stop: acknowledged")
    client.locator("#clientsClose").click()
    expect(frame.get_by_role("button", name="Coding session", exact=True)).to_be_visible()

    page.goto(arena.url + "/loom?task=" + task)
    page.get_by_role("button", name="Coding session", exact=True).click()
    page.get_by_role("button", name="Open the session").click()
    expect(client.locator("#clientSession")).to_have_value(sid)
    expect(client.locator("#clientSession")).to_be_disabled()
    assert "task=" + task in page.url

    page.goto(arena.url + "/?client_session=" + "0" * 64)
    expect(client.locator("#clientState")).to_have_text("This session is not available")
    expect(client.locator("#clientSession")).to_be_disabled()
    expect(client.locator("#clientSend")).to_be_disabled()
    expect(client.locator("#clientStop")).to_be_disabled()


def test_adaptive_review_is_opt_in(arena, engine, configured):
    _, caller, _, _ = configured
    url = "/v1/chat/completions"
    review = body(messages=[{"role": "user", "content": "Review this patch"}])
    for request, expected in [
        (review, 1),
        (body(arena_review="adaptive"), 1),
        (review | {"arena_review": "adaptive"}, 3),
    ]:
        before = len(engine.requests)
        result = caller.post(url, json=request)
        assert result.status_code == 200, result.text
        assert len(engine.requests) - before == expected
    assert caller.post(url, json=body(arena_review="bad")).status_code == 400
