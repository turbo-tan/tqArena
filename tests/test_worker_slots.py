import asyncio
import json

import httpx
import pytest

from tq_arena.worker_slots import hold, validate_endpoint


@pytest.mark.parametrize("stop", [False, True])
def test_board_waits_before_worker_and_releases_even_on_stop(monkeypatch, stop):
    monkeypatch.setenv("TQ_ARENA_FLEET_SLOTS", "1")
    monkeypatch.setenv("TQ_ARENA_FLEET_BOARD", "http://board.test")

    async def scenario():
        calls = []
        waiting = asyncio.Event()
        ready = asyncio.Event()
        holder = ""

        async def board(request):
            nonlocal holder
            calls.append((request.method, request.url.path))
            if request.method == "POST" and request.url.path == "/api/wait":
                holder = json.loads(request.content)["holder"]
                return httpx.Response(200, json={"wait": 9})
            if request.url.path == "/api/wait":
                waiting.set()
                await ready.wait()
                return httpx.Response(200, json={"claim": {"id": 12}})
            if request.url.path == "/api/claim":
                return httpx.Response(200, json={"live": True, "holder": holder, "machine": ".20", "resource": "gpu"})
            assert json.loads(request.content)["holder"] == holder
            return httpx.Response(200, json={})

        running = asyncio.Event()

        async def worker():
            async with hold(".20", "abc", transport=httpx.MockTransport(board)):
                running.set()
                await asyncio.Future()

        job = asyncio.create_task(worker())
        await waiting.wait()
        assert not running.is_set()
        if not stop:
            ready.set()
            await running.wait()
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        assert calls[-1] == ("POST", "/api/cancel" if stop else "/api/release")

    asyncio.run(scenario())


def test_requires_pinned_engine(monkeypatch):
    monkeypatch.setenv("TQ_ARENA_FLEET_MACHINES", '{".20": "10.0.0.77"}')
    validate_endpoint({"kind": "tqllm", "base_url": "http://10.0.0.77:8086/v1"}, ".20")
    with pytest.raises(ValueError, match="pinned"):
        validate_endpoint({"kind": "tqllm", "base_url": "http://10.0.0.88:18900/v1"}, ".20")


def test_no_fleet_machines_or_board_unless_configured(monkeypatch):
    from tq_arena.worker_slots import board, machines
    monkeypatch.delenv("TQ_ARENA_FLEET_MACHINES", raising=False)
    monkeypatch.delenv("TQ_ARENA_FLEET_BOARD", raising=False)
    assert machines() == {}
    with pytest.raises(ValueError, match="TQ_ARENA_FLEET_BOARD"):
        board()
    with pytest.raises(ValueError, match="pinned"):
        validate_endpoint({"kind": "tqllm", "base_url": "http://192.168.50.77:8086/v1"}, ".20")


@pytest.mark.parametrize("stop_while_queued", [False, True])
def test_loom_waits_on_the_ops_http_board(arena, engine, monkeypatch, stop_while_queued):
    """Use the real Ops routes and worker, with a loopback model fixture."""
    import time

    monkeypatch.setenv("TQ_ARENA_OPS", "1")
    monkeypatch.setenv("TQ_ARENA_FLEET_SLOTS", "1")
    monkeypatch.setenv("TQ_ARENA_FLEET_BOARD", arena.url)
    monkeypatch.setenv("TQ_ARENA_FLEET_MACHINES", '{".20":"127.0.0.1"}')
    (arena.data / "ops-machines.json").write_text(json.dumps({"machines": [{"name": ".20", "desc": "Fixture GPU"}]}))
    arena.restart()

    def ok(response):
        assert response.is_success, response.text
        return response.json()

    def wait_for(predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(.05)
        pytest.fail("Worker did not reach the expected reservation state")

    def slot():
        return next(row for row in ok(arena.get("/api/schedule"))["slots"]
                    if row["machine"] == ".20" and row["resource"] == "gpu")

    engine_id = "fixture-worker"
    config = ok(arena.get("/api/config"))
    config["engines"].append({"id": engine_id, "kind": "tqllm", "base_url": engine.url,
                              "name": "Worker fixture", "model": "fixture-model"})
    ok(arena.put("/api/config", config))
    profile = ok(arena.post("/api/profiles", {"name": "Worker", "engine": engine_id, "model": "fixture-model"}))
    ok(arena.post("/api/loom/agents", {"name": "worker", "profile_id": profile["id"]}))
    room = ok(arena.post("/api/rooms", {"settings": {"reply_limit": 0}}))["id"]
    ok(arena.put(f"/api/rooms/{room}/task", {"title": "Check slot", "goal": "Return a response",
        "worker_budget": {"gpu_machine": ".20", "steps": 2 if stop_while_queued else 1}}))
    claim = ok(arena.post("/api/claim", {"machine": ".20", "resource": "gpu",
        "holder": "test-holder", "task": "Occupy the fixture GPU", "hours": .1}))
    ok(arena.post(f"/api/rooms/{room}/task/dispatch", {}))
    wait_for(lambda: len(slot().get("queue", [])) == 1)
    assert engine.requests == []
    task_url = f"/api/rooms/{room}/task"
    assert ok(arena.get(task_url))["worker"] == {
        "active": True, "note": "waiting for GPU slot", "can_retry": False, "exhausted": [],
        "blocked": None, "busy_with": None,
    }
    assert arena.post(task_url + "/retry", {}).status_code == 409

    if stop_while_queued:
        assert ok(arena.post(f"/api/rooms/{room}/task/stop", {})) == {"stopped": 1}
        wait_for(lambda: ok(arena.get(task_url))["worker"]["can_retry"])
        assert not slot().get("queue")
        assert engine.requests == []
        assert ok(arena.get(task_url))["worker"]["note"] == "stopped by owner"
        assert ok(arena.get(task_url))["worker_usage"] == {}
        assert arena.post(task_url + "/retry", {}).status_code == 202
        wait_for(lambda: len(slot().get("queue", [])) == 1)
        assert engine.requests == []

    ok(arena.post("/api/release", {"id": claim["id"], "holder": "test-holder", "note": "Fixture finished"}))
    wait_for(lambda: bool(engine.requests))
    wait_for(lambda: slot()["state"] == "free" and not slot().get("queue"))
    wait_for(lambda: not ok(arena.get(task_url))["worker"]["active"])
    assert ok(arena.get(task_url))["worker_usage"]["steps"] == 1
    if stop_while_queued:
        assert arena.post(task_url + "/retry", {}).status_code == 202
        wait_for(lambda: len(engine.requests) == 2 and not ok(arena.get(task_url))["worker"]["active"])
        assert ok(arena.get(task_url))["worker_usage"]["steps"] == 2
        assert ok(arena.get(task_url))["worker_usage"]["tokens"] == 48
    assert "steps" in ok(arena.get(task_url))["worker"]["exhausted"]
    assert arena.post(task_url + "/retry", {}).status_code == 409


def test_retry_stays_off_while_the_worker_engine_is_missing(arena, engine):
    """A worker whose profile lost its engine shows why; Retry comes back only once the engine exists again."""
    def ok(response):
        assert response.is_success, response.text
        return response.json()

    engine_id = "fixture-gone"
    config = ok(arena.get("/api/config"))
    config["engines"].append({"id": engine_id, "kind": "tqllm", "base_url": engine.url, "name": "Gone", "model": "fixture-model"})
    ok(arena.put("/api/config", config))
    profile = ok(arena.post("/api/profiles", {"name": "Gone", "engine": engine_id, "model": "fixture-model"}))
    ok(arena.post("/api/loom/agents", {"name": "gone", "profile_id": profile["id"]}))
    room = ok(arena.post("/api/rooms", {"settings": {"reply_limit": 0}}))["id"]
    url = f"/api/rooms/{room}/task"
    ok(arena.put(url, {"title": "Check", "goal": "Return a response"}))
    ok(arena.post(url + "/dispatch", {}))
    config = ok(arena.get("/api/config"))
    saved = [e for e in config["engines"] if e["id"] == engine_id]
    config["engines"] = [e for e in config["engines"] if e["id"] != engine_id]
    ok(arena.put("/api/config", config))
    worker = ok(arena.get(url))["worker"]
    assert worker["blocked"] == "error: its model profile or engine was removed"
    assert worker["can_retry"] is False
    assert arena.post(url + "/retry", {}).status_code == 409
    config["engines"] += saved
    ok(arena.put("/api/config", config))
    worker = ok(arena.get(url))["worker"]
    assert worker["blocked"] is None
