import asyncio
import json
import os
import signal
import subprocess
import sys
import time

import httpx
import pytest
from playwright.sync_api import expect

from tq_arena import node_worker
from tq_arena.store import DuckDBStore

MACHINES = {"machines": [{"name": "demo-a", "desc": "Demo A"}, {"name": "demo-b", "desc": "Demo B"}]}


def checked(response, status=200):
    assert response.status_code == status
    return response.json()


@pytest.fixture
def ops_arena(arena, monkeypatch):
    monkeypatch.setenv("TQ_ARENA_OPS", "1")
    (arena.data / "ops-machines.json").write_text(json.dumps(MACHINES))
    arena.restart()
    with httpx.Client(base_url=arena.url, trust_env=False, timeout=10) as owner:
        setup = checked(owner.post("/api/auth/setup", json={"username": "owner", "password": "node test password"}))
        owner.headers["X-Arena-CSRF"] = setup["csrf"]
        rid = checked(owner.post("/api/rooms", json={"settings": {"reply_limit": 0}}), 201)["id"]
        checked(owner.put(f"/api/rooms/{rid}/task", json={"title": "Booked deployment"}))
        yield arena, owner, rid


def test_booking_conflicts_with_legacy_claims_and_renews(tmp_path):
    db = DuckDBStore(tmp_path / "ops.duckdb")
    try:
        db.ops_seed(MACHINES, "fixture")
        assert db.ops_book("first", "demo-a", "gpu", 2000, 2600, 1000)[0] == 201
        assert db.ops_book("second", "demo-a", "gpu", 2300, 2700, 1000)[0] == 409
        assert db.ops_book("first", "demo-b", "gpu", 2600, 3200, 1000)[0] == 409
        assert db.ops_book("second", "demo-a", "gpu", 2600, 3200, 1000)[0] == 201
        assert db.ops_claim("demo-a", "gpu", "demo-user", "Overlaps a booking", hours=1, now=1000)[1]["error"] == "booked"
        claim = db.ops_claim("demo-a", "gpu", "demo-user", "Ends before booking", hours=.1, now=1000)[1]["id"]
        assert db.ops_renew(claim, "demo-user", 1, now=1001)[1]["error"] == "booked"
        assert db.ops_book("other", "demo-a", "gpu", 1100, 1200, 1001)[0] == 409
        assert db.ops_claim("demo-a", "cpu", "cpu-user", "Separate resource", now=1000)[0] == 200
    finally:
        db.close()


def test_node_lease_is_machine_scoped_revocable_and_tied_to_task(ops_arena):
    arena, owner, rid = ops_arena
    endpoint = f"/api/rooms/{rid}/bookings"
    current = time.time()
    booking = {"machine": "demo-a", "resource": "gpu", "starts": current + 1, "ends": current + 91}
    assert arena.post(endpoint, booking).status_code == 401
    bid = checked(owner.post(endpoint, json=booking), 201)["id"]
    activity = checked(owner.get(f"/api/rooms/{rid}/task"))["booking_activity"]
    assert activity["status"] == "scheduled"
    assert activity["machine"] == "demo-a" and activity["node_last_seen"] is None
    enroll = {"machine": "demo-a", "resource": "gpu"}
    assert arena.post("/api/ops/nodes", enroll).status_code == 401
    node = checked(owner.post("/api/ops/nodes", json=enroll), 201)
    assert owner.post("/api/ops/nodes", json=enroll).status_code == 409
    other = checked(owner.post("/api/ops/nodes", json=enroll | {"machine": "demo-b"}), 201)
    headers, wrong = ({"Authorization": "Bearer " + n["key"]} for n in (node, other))
    assert arena.post("/node/v1/poll", {}).status_code == 401
    assert owner.post(f"/api/rooms/{rid}/task/dispatch", json={}).status_code == 409
    assert "key" not in str(checked(owner.get("/api/ops/nodes")))
    with httpx.Client(base_url=arena.url, trust_env=False, timeout=10) as c:
        def poll(payload, authorization=headers, status=200):
            return checked(c.post("/node/v1/poll", json=payload, headers=authorization), status)
        assert poll({}, wrong) == {"job": None}
        assert c.post("/node/v1/poll", json={"argv": ["tqserve"]}, headers=headers).status_code == 422
        assert c.post("/api/ops/nodes", json=enroll, headers=headers).status_code == 401
        time.sleep(1.05)
        job = poll({})["job"]
        assert job["task_id"] == rid and job["id"] == bid and 0 < job["lease_seconds"] <= 20
        assert poll({}) == {"job": None}
        assert poll({"job_id": bid, "result": "completed"}, wrong) == {"job": None}
        card = checked(owner.get(f"/api/rooms/{rid}/task"))
        assert card["bookings"][0]["state"] == "running"
        assert card["booking_activity"]["status"] == "leased"
        assert card["booking_activity"]["node_last_seen"] >= current
        assert "key_digest" not in card["booking_activity"]
        claim = checked(owner.get("/api/claim", params={"id": job["claim_id"]}))
        assert claim["live"] and claim["machine"] == "demo-a"
        assert owner.post("/api/release", json={"id": job["claim_id"], "holder": claim["holder"]}).status_code == 409
        checked(owner.delete(endpoint + "/" + bid))
        assert poll({"job_id": bid}) == {"job": None}
        assert checked(owner.get("/api/claim", params={"id": job["claim_id"]}))["live"]
        assert poll({"job_id": bid, "result": "stopped"}) == {"job": None}
        assert checked(owner.get(f"/api/rooms/{rid}/task"))["booking_activity"]["status"] == "cancelled"
        assert not checked(owner.get("/api/claim", params={"id": job["claim_id"]}))["live"]
        checked(owner.delete("/api/ops/nodes/" + node["id"]))
        poll({}, status=401)


def test_activity_reports_an_unenrolled_node_after_window_opens(ops_arena):
    _, owner, rid = ops_arena
    checked(owner.post(f"/api/rooms/{rid}/bookings", json={
        "machine": "demo-a", "resource": "cpu", "ends": time.time() + 90,
    }), 201)
    activity = checked(owner.get(f"/api/rooms/{rid}/task"))["booking_activity"]
    assert activity["status"] == "needs_node"
    assert activity["resource"] == "cpu"


def test_node_starts_local_preset_and_releases_after_cancel(ops_arena, tmp_path):
    arena, owner, rid = ops_arena
    current = time.time()
    endpoint = f"/api/rooms/{rid}/bookings"
    bid = checked(owner.post(endpoint, json={
        "machine": "demo-a", "resource": "gpu", "ends": current + 75,
    }), 201)["id"]
    node = checked(owner.post("/api/ops/nodes", json={"machine": "demo-a", "resource": "gpu"}), 201)
    key, preset = tmp_path / "node.key", tmp_path / "tqserve.json"
    key.write_text(node["key"])
    key.chmod(0o600)
    log = tmp_path / "fixture-tqserve.log"
    binary = tmp_path / "tqserve"
    binary.write_text("#!/bin/sh\n[ \"$1\" = --host ] && [ \"$2\" = 127.0.0.1 ] || exit 1\n"
                      f"echo ready > '{log}'\ntrap 'echo stopped >> \"{log}\"; exit 0' TERM\n"
                      "while :; do sleep 1; done\n")
    binary.chmod(0o700)
    preset.write_text(json.dumps([str(binary)]))
    with subprocess.Popen(
        [sys.executable, "-m", "tq_arena.node_worker", "--hub", arena.url, "--key-file", str(key), "--preset", str(preset)],
        cwd=arena.root, env={**os.environ, "PYTHONPATH": str(arena.root)},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    ) as proc:
        def wait_for(predicate):
            limit = time.monotonic() + 12
            while time.monotonic() < limit:
                if predicate():
                    return
                assert proc.poll() is None, proc.stdout.read().decode()
                time.sleep(.1)
            pytest.fail("Node did not make the expected transition")
        try:
            wait_for(lambda: log.exists() and "ready" in log.read_text())
            card = checked(owner.get(f"/api/rooms/{rid}/task"))
            assert card["bookings"][0]["state"] == "running"
            checked(owner.delete(endpoint + "/" + bid))
            wait_for(lambda: "stopped" in log.read_text())
            wait_for(lambda: checked(owner.get(f"/api/rooms/{rid}/task"))["bookings"][0]["result"] == "stopped")
        finally:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=10)


def test_node_stops_when_the_hub_cannot_renew_its_lease(tmp_path, monkeypatch):
    marker = tmp_path / "state"
    binary = tmp_path / "tqserve"
    binary.write_text("#!/bin/sh\n"
                      f"trap 'echo stopped >> \"{marker}\"; exit 0' TERM\n"
                      f"echo ready > '{marker}'\n"
                      "while :; do sleep 1; done\n")
    binary.chmod(0o700)
    monkeypatch.setattr(node_worker, "HTTP_TIMEOUT", .10)
    monkeypatch.setattr(node_worker, "POLL_INTERVAL", .05)
    monkeypatch.setattr(node_worker, "STOP_MARGIN", .15)
    calls = 0

    async def handle(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json={"job": {"id": "fixture", "task_id": "task", "lease_seconds": .7}})
        raise httpx.ConnectError("isolated test disconnection", request=request)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle), base_url="https://hub.test") as client:
            await asyncio.wait_for(node_worker.supervise(
                client, [str(binary)], lambda: marker.exists() and "stopped" in marker.read_text(),
            ), timeout=4)

    asyncio.run(run())
    assert marker.read_text().splitlines() == ["ready", "stopped"]


@pytest.mark.e2e
@pytest.mark.critical
def test_mobile_task_booking_and_node_management(page, ops_arena):
    arena, owner, rid = ops_arena
    page.context.add_cookies([{"name": "arena_session", "value": owner.cookies["arena_session"], "url": arena.url}])
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(arena.url + "/?task=" + rid)
    frame = page.frame_locator("#loomFrame")
    start = frame.get_by_role("button", name="Book a machine", exact=True)
    expect(start).to_be_in_viewport()
    start.click()
    dialog = frame.get_by_role("dialog", name="Book a machine")
    dialog.get_by_role("combobox", name="Machine", exact=True).select_option("demo-a")
    dialog.get_by_role("checkbox", name="Start now").check()
    expect(dialog.locator("#bookingStarts")).to_be_hidden()
    dialog.get_by_role("button", name="Reserve", exact=True).click()
    card = frame.get_by_role("region", name="Machine bookings")
    expect(card.get_by_text("demo-a, GPU", exact=True)).to_be_visible()
    activity = frame.locator(".task-activity")
    expect(activity.get_by_role("status")).to_have_text("The machine has no key yet. demo-a, GPU")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    frame.get_by_role("button", name="Machine programs", exact=True).click()
    nodes = frame.get_by_role("dialog", name="Machine programs")
    expect(nodes.get_by_label("Machine key (shown once)")).to_be_hidden()
    nodes.get_by_role("combobox", name="Machine", exact=True).select_option("demo-a")
    nodes.get_by_role("button", name="Make a key", exact=True).click()
    expect(nodes.get_by_label("Machine key (shown once)")).to_be_visible()
    expect(nodes.get_by_label("Machine key (shown once)")).to_have_attribute("type", "password")
    nodes.get_by_role("button", name="Show key", exact=True).click()
    expect(nodes.get_by_label("Machine key (shown once)")).to_have_attribute("type", "text")
    nodes.get_by_role("button", name="Close", exact=True).click()
    frame.get_by_role("button", name="Machine programs", exact=True).click()
    expect(nodes.get_by_label("Machine key (shown once)")).to_be_hidden()
    expect(nodes.get_by_text("Not connected yet", exact=True)).to_be_visible()
    nodes.get_by_role("button", name="Close", exact=True).click()
    activity.locator("summary").click()
    draft = frame.get_by_role("textbox", name="Comment", exact=True)
    draft.fill("Keep this draft during a refresh.")
    expect(activity.get_by_role("status")).to_have_text("Waiting for the machine to connect. demo-a, GPU")
    expect(draft).to_have_value("Keep this draft during a refresh.")
    expect(draft).to_be_focused()
    expect(activity.get_by_text("Never", exact=True)).to_be_visible()
    page.get_by_role("button", name="All tasks").click()  # the tabs come back
    page.get_by_role("button", name="Tasks menu").click()
    page.get_by_role("menuitem", name="Machines").click()
    expect(page).to_have_url(arena.url + "/?view=tasks&section=machines")
    link = frame.get_by_role("link", name="Open task", exact=True)
    expect(link).to_have_attribute("href", "/?task=" + rid)
    link.click()
    expect(card.get_by_text("demo-a, GPU", exact=True)).to_be_visible()
    expect(activity.get_by_role("status")).to_have_text("Waiting for the machine to connect. demo-a, GPU")
