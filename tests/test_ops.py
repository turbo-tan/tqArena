"""tqArena Ops store: the reference slots board's semantics (cases ported from reference board test_slots.py) on DuckDB."""
import json
import time
import urllib.request
from types import SimpleNamespace

import pytest

from tq_arena.ops_import import ReadOnlyBoard, fetch_snapshot
from tq_arena.ops_store import OWNER, RESOURCES
from tq_arena.store import DuckDBStore

# slots.<fn>(db, ...) -> db.ops_<fn>(...), so the ported cases read like the originals
slots = SimpleNamespace(**{n: (lambda n: lambda db, *a, **k: getattr(db, "ops_" + n)(*a, **k))(n) for n in (
    "claim", "release", "renew", "wait", "wait_status", "bump", "cancel", "grant", "claim_status", "observe", "usage", "schedule",
    "task_add", "task_next", "task_done", "task_block", "task_requeue", "heartbeat", "tasks", "board_md")}, OWNER=OWNER)


# test machines (neutral descriptions); a real install gets its list from a seed file or the add-machine route
MACHINES = {"machines": [{"name": n, "desc": d, "kind": k} for n, d, k in (
    (".10", "desktop 3090", "3090"), (".20", "3090 box", "3090"), (".30", "GB10 box", "gb10"), (".40", "GB10 box 2", "gb10"),
    (".50", "5060 Ti box", "5060ti"), ("mac", "Mac", "mac"), (".60", "CPU only", "cpu"), (".70", "3090 workstation", "3090"))],
    "host_names": ["devbox", "gpu-box", "devuser"]}


@pytest.fixture
def db(tmp_path):
    (tmp_path / "ops-machines.json").write_text(json.dumps(MACHINES))
    store = DuckDBStore(tmp_path / "arena.duckdb")
    yield store
    store.close()


# ---- claims ----
def test_second_claim_on_same_slot_is_refused(db):
    assert slots.claim(db, ".20", "gpu", "claude", "suite")[0] == 200
    code, body = slots.claim(db, ".20", "gpu", "max", "other")
    assert (code, body["holder"], body["error"]) == (409, "claude", "taken")
    assert slots.claim(db, ".20", "cpu", "max", "build")[0] == 200


def test_release_needs_holder_then_frees(db):
    cid = slots.claim(db, ".40", "gpu", "claude", "x")[1]["id"]
    assert slots.release(db, cid, "max")[0] == 404
    assert slots.release(db, cid, "claude")[0] == 200
    assert slots.release(db, cid, "claude")[0] == 404
    assert slots.claim(db, ".40", "gpu", "max", "y")[0] == 200


def test_expired_claim_frees_the_slot(db):
    slots.claim(db, ".30", "gpu", "alpha", "x", hours=0.1, now=1000.0)
    assert slots.claim(db, ".30", "gpu", "claude", "y", now=1000.0 + 400)[0] == 200


def test_renew_extends_only_a_live_claim_of_its_holder(db):
    cid = slots.claim(db, ".20", "gpu", "a", "x", hours=0.1, now=1000.0)[1]["id"]
    assert slots.renew(db, cid, "b", 2, now=1100.0)[0] == 404
    assert slots.renew(db, cid, "a", 2, now=1100.0) == (200, {"renewed": cid})
    assert slots.claim(db, ".20", "gpu", "b", "y", now=1100.0 + 3600)[1]["error"] == "taken"   # past the old 0.1 h end
    assert slots.renew(db, cid, "a", 2, now=1100.0 + 7300)[0] == 404                          # expired: renew refused
    assert slots.claim(db, ".20", "gpu", "b", "y", now=1100.0 + 7300)[0] == 200


def test_hours_clamped_and_ids_count_up(db):
    a = slots.claim(db, ".20", "gpu", "a", "x", hours=500, now=1000.0)[1]
    b = slots.claim(db, ".20", "cpu", "a", "x", hours=0, now=1000.0)[1]
    assert (a["id"], b["id"]) == (1, 2)
    assert slots.claim_status(db, 1, now=1000.0)[1]["until"] == 1000.0 + 72 * 3600
    assert slots.claim_status(db, 2, now=1000.0)[1]["until"] == pytest.approx(1000.0 + 360)


def test_unknown_machine_and_resource_rejected(db):
    assert slots.claim(db, ".12", "gpu", "a", "b")[0] == 400
    assert slots.claim(db, ".20", "tpu", "a", "b")[0] == 400
    assert slots.claim(db, ".20", "gpu", "a", " ")[0] == 400


def test_trex_11_is_a_machine_and_its_host_name_is_not_a_holder(db):
    assert slots.claim(db, ".70", "gpu", "claude", "magnitude race")[0] == 200
    assert slots.claim(db, ".70", "cpu", "devbox", "build")[0] == 400


def test_schedule_lists_every_slot_and_history(db):
    cid = slots.claim(db, ".20", "gpu", "a", "suite", now=1000.0)[1]["id"]
    slots.claim(db, ".40", "gpu", "b", "old", hours=0.1, now=1000.0)
    slots.release(db, cid, "a", "GSM8K 97.0")
    s = slots.schedule(db, now=1000.0 + 600)
    assert len(s["slots"]) == len(db.ops_machines()) * len(RESOURCES)
    assert [r["machine"] for r in s["slots"][:4]] == [".10", ".10", ".20", ".20"]
    assert [r["resource"] for r in s["slots"][:2]] == ["gpu", "cpu"]
    assert all(r["state"] == "free" for r in s["slots"])
    assert {h["task"]: h["note"] for h in s["history"]} == {"suite": "GSM8K 97.0", "old": "expired"}


# ---- queue ----
def test_owner_waits_go_first_and_bump_moves_a_wait_ahead(db):
    cid = slots.claim(db, ".40", "gpu", "a", "running")[1]["id"]
    w1 = slots.wait(db, ".40", "gpu", "b", "normal 1")[1]["wait"]
    w2 = slots.wait(db, ".40", "gpu", "c", "normal 2")[1]["wait"]
    w3 = slots.wait(db, ".40", "gpu", "d", "owner asked", priority=slots.OWNER)[1]["wait"]
    pos = lambda w: slots.wait_status(db, w)[1]["position"]
    assert (pos(w3), pos(w1), pos(w2)) == (1, 2, 3)
    slots.bump(db, w2)
    assert (pos(w2), pos(w3), pos(w1)) == (1, 2, 3)
    slots.release(db, cid, "a", "done")
    assert "claim" in slots.wait_status(db, w2)[1]
    assert slots.bump(db, 999)[0] == 404


def test_host_names_are_not_holders(db):
    for h in ("devuser@gpu-box", "gpu-box", "devuser", ".40"):
        assert slots.claim(db, ".20", "gpu", h, "t")[0] == 400, h
        assert slots.wait(db, ".20", "gpu", h, "t")[0] == 400, h
    assert slots.claim(db, ".20", "gpu", "worker5", "t")[0] == 200


def test_fifo_head_gets_the_slot_on_release(db):
    cid = slots.claim(db, ".20", "gpu", "a", "suite")[1]["id"]
    w1 = slots.wait(db, ".20", "gpu", "b", "next")[1]
    w2 = slots.wait(db, ".20", "gpu", "c", "after")[1]
    assert (w1["position"], w2["position"]) == (1, 2)
    assert slots.claim(db, ".20", "gpu", "d", "jump")[1]["error"] == "taken"
    slots.release(db, cid, "a", "done")
    granted = slots.wait_status(db, w1["wait"])[1]["claim"]
    assert slots.claim_status(db, granted["id"])[1]["holder"] == "b"
    assert slots.wait_status(db, w2["wait"])[1]["position"] == 1
    assert slots.claim(db, ".20", "gpu", "d", "jump")[0] == 409


def test_plain_claim_cannot_jump_a_queue_on_a_free_slot(db):
    slots.claim(db, ".40", "gpu", "a", "x", hours=0.1, now=1000.0)
    w = slots.wait(db, ".40", "gpu", "b", "y", now=1000.0)[1]
    code, body = slots.claim(db, ".40", "gpu", "d", "jump", now=2000.0)   # a's claim has expired
    assert (code, body["error"]) == (409, "queued")
    assert slots.grant(db, now=2000.0) == [(w["wait"], 2)]
    assert "claim" in slots.wait_status(db, w["wait"])[1]


def test_free_slot_with_no_queue_claims_at_once_and_cancel_leaves_queue(db):
    assert "claim" in slots.wait(db, ".30", "gpu", "a", "x")[1]
    w = slots.wait(db, ".30", "gpu", "b", "y")[1]
    assert slots.cancel(db, w["wait"], "zz")[0] == 404
    assert slots.cancel(db, w["wait"], "b")[0] == 200
    assert slots.wait_status(db, w["wait"])[1] == {"wait": w["wait"], "cancelled": True}
    row = next(s for s in slots.schedule(db)["slots"] if s["machine"] == ".30" and s["resource"] == "gpu")
    assert row["queue"] == []


# ---- watcher ----
def test_gpu_work_without_a_claim_is_flagged_and_services_are_not(db):
    procs = [{"pid": 1, "cmd": "/x/tqllm-fdcfb5c/build/tqserve --port 18098"}, {"pid": 2, "cmd": "python bench.py"}]
    now = time.time()
    out = slots.observe(db, ".40", procs, 90, services=["tqllm-fdcfb5c/build/tqserve"], now=now)
    assert [p["pid"] for p in out["unclaimed"]] == [2]
    assert slots.claim(db, ".40", "gpu", "a", "bench", now=now)[1]["error"] == "gpu busy"
    code, c = slots.claim(db, ".40", "gpu", "a", "bench", now=now, adopt=True)
    assert code == 200
    assert "adopted running work" in slots.claim_status(db, c["id"])[1]["task"]
    assert slots.observe(db, ".40", procs, 90, now=now + 10)["unclaimed"] == []


def test_idle_claim_released_after_grace_and_queue_head_gets_it(db):
    cid = slots.claim(db, ".20", "gpu", "a", "suite", hours=8, now=1000.0)[1]["id"]
    w = slots.wait(db, ".20", "gpu", "b", "next", now=1000.0)[1]
    slots.observe(db, ".20", [], 0, now=1100.0)
    assert slots.observe(db, ".20", [], 0, now=1100.0 + 1800)["released"] == []
    slots.observe(db, ".20", [{"pid": 3, "cmd": "tqserve"}], 80, now=1100.0 + 2000)
    slots.observe(db, ".20", [], 0, now=1100.0 + 2100)
    assert slots.observe(db, ".20", [], 0, now=1100.0 + 2100 + 3000)["released"] == []
    assert slots.observe(db, ".20", [], 0, now=1100.0 + 2100 + 3600)["released"] == [cid]
    assert "claim" in slots.wait_status(db, w["wait"])[1]


def test_unreachable_box_never_releases(db):
    slots.claim(db, ".30", "gpu", "a", "x", hours=8, now=1000.0)
    for t in (1100.0, 1100.0 + 4000, 1100.0 + 8000):
        assert slots.observe(db, ".30", [], None, reachable=False, now=t)["released"] == []


def test_check_reports_a_watcher_release(db):
    cid = slots.claim(db, ".20", "gpu", "a", "x", hours=8)[1]["id"]
    assert slots.claim_status(db, cid)[1]["live"]
    t = time.time()
    slots.observe(db, ".20", [], 0, now=t)
    slots.observe(db, ".20", [], 0, now=t + 3700)
    st = slots.claim_status(db, cid)[1]
    assert not st["live"] and "auto-released" in st["note"]


def test_claim_waits_while_the_gpu_still_runs_unclaimed_work(db):
    now = time.time()
    cid = slots.claim(db, ".10", "gpu", "a", "determinism server", now=now)[1]["id"]
    slots.release(db, cid, "a", "done")
    slots.observe(db, ".10", [{"pid": 7, "cmd": "tqserve --port 18099"}], 60, now=now + 1)
    code, body = slots.claim(db, ".10", "gpu", "a", "ncu run", now=now + 2)
    assert (code, body["error"]) == (409, "gpu busy")
    w = slots.wait(db, ".10", "gpu", "a", "ncu run", now=now + 2)[1]
    assert w["position"] == 1
    slots.observe(db, ".10", [], 0, now=now + 120)
    slots.grant(db, now=now + 125)
    assert "claim" in slots.wait_status(db, w["wait"])[1]
    slots.observe(db, ".40", [{"pid": 9, "cmd": "x/tqllm-fdcfb5c/build/tqserve"}], 90, services=["tqllm-fdcfb5c/build/tqserve"], now=now)
    assert slots.claim(db, ".40", "gpu", "b", "y", now=now + 1)[0] == 200


def test_usage_shares_services_as_owner_and_window(db):
    now = 100000.0
    brain = [{"pid": 1, "cmd": "~/x/flashnext-gb10.tqfn --tokenizer flashnext-tokenizer.gguf --name omega"}]
    sv = [{"match": "flashnext-gb10.tqfn --tokenizer flashnext-tokenizer.gguf --name omega", "owner": "omega", "blocks": True}]
    for k in range(30):
        slots.observe(db, ".40", brain, 90, services=sv, now=now + 120 * k)
    assert slots.observe(db, ".40", brain, 90, services=sv, now=now + 3600)["unclaimed"] == []
    assert slots.claim(db, ".40", "gpu", "x", "y", now=now + 3601)[1]["error"] == "gpu busy"
    u = slots.usage(db, hours=2, now=now + 3700)["machines"][".40"]
    assert (u["by"][0]["who"], u["by"][0]["kind"], u["used_share"]) == ("omega", "service", 1.0)
    for k in range(40):
        c = slots.claim(db, ".20", "gpu", "a", f"t{k}", now=now + k)[1]["id"]
        slots.release(db, c, "a", f"r{k}")
    assert len(slots.schedule(db, hours=24)["history"]) == 40
    assert len(slots.schedule(db)["history"]) == 30


# ---- work queue ----
def add(db, title, **k):
    k.setdefault("gate", "done when x")
    return slots.task_add(db, title, k.pop("lane", "lane"), **k)[1]["id"]


def test_next_takes_highest_fitting_item_and_claims_its_slot(db):
    low = add(db, "filler", priority=9)
    add(db, "mac only", priority=0, need_machine="mac")
    add(db, "for b", priority=1, owner="b")
    top = add(db, "owner ask", priority=0, need_machine="gb10")
    code, r = slots.task_next(db, "a", ".40")
    assert (code, r["item"]["id"], r["item"]["state"]) == (200, top, "running")
    assert slots.claim(db, ".40", "gpu", "z", "x")[0] == 409
    assert slots.task_next(db, "a", ".20")[1]["item"]["id"] == low
    assert slots.task_next(db, "a", ".10")[0] == 404


def test_busy_slot_leaves_item_queued(db):
    slots.claim(db, ".20", "gpu", "other", "busy")
    q = add(db, "x")
    code, r = slots.task_next(db, "a", ".20")
    assert (code, r["error"], db._task(q)["state"]) == (409, "slot not free", "queued")


def test_done_and_block_release_the_slot_and_record(db):
    q = add(db, "x")
    cid = slots.task_next(db, "a", ".30")[1]["claim"]["id"]
    assert slots.task_done(db, q, "b", "r")[0] == 403
    assert slots.task_done(db, q, "a", " ")[0] == 400
    code, t = slots.task_done(db, q, "a", "128K 91 tok/s", "results/x.md")
    assert (t["state"], t["result"], t["evidence"]) == ("done", "128K 91 tok/s", "results/x.md")
    st = slots.claim_status(db, cid)[1]
    assert not st["live"] and st["note"] == "128K 91 tok/s"
    q2 = add(db, "y")
    slots.task_next(db, "a", ".30")
    assert slots.task_block(db, q2, "a", "needs owner key")[1]["state"] == "blocked"
    assert slots.task_requeue(db, q2)[1]["state"] == "queued"
    assert slots.task_requeue(db, q2)[0] == 404
    assert slots.task_done(db, "q99", "a", "r")[0] == 404


def test_add_validates_and_board_renders(db):
    assert slots.task_add(db, "x", "l", gate="")[0] == 400
    assert slots.task_add(db, "x", "l", need_machine="tpu", gate="g")[0] == 400
    assert slots.task_add(db, "x", "l", need_res="ram", gate="g")[0] == 400
    add(db, "a | b", priority=1)
    slots.heartbeat(db, "a", "q1")
    slots.heartbeat(db, "a", "")  # an empty heartbeat keeps the last `doing`
    md = slots.board_md(db)
    assert "| q1 a / b | P1 |" in md
    assert slots.tasks(db)["agents"][0]["name"] == "a" and slots.tasks(db)["agents"][0]["doing"] == "q1"


# ---- importer ----
class Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return json.dumps(self.body).encode()


def test_read_only_board_refuses_writes_and_marking_notices_read():
    board = ReadOnlyBoard("http://board.test")
    for path in ("/api/wait", "/api/claim", "/api/release", "/api/task/add"):
        with pytest.raises(ValueError):
            board.get(path)
    with pytest.raises(ValueError):
        board.get("/api/inbox", agent="a", read=1)


def test_import_keeps_ids_and_new_ids_follow_them(db, tmp_path):
    src = DuckDBStore(tmp_path / "src.duckdb")
    now = time.time()
    for k in range(5):
        cid = src.ops_claim(".30", "cpu", "a", f"old {k}", now=now - 600)[1]["id"]
        src.ops_release(cid, "a", f"r{k}", now=now - 500)
    held = src.ops_claim(".20", "gpu", "a", "live job", hours=3, now=now)[1]["id"]
    wid = src.ops_wait(".20", "gpu", "b", "queued", now=now, priority=OWNER)[1]["wait"]
    src.ops_task_add("item", "lane", gate="g", now=now)
    src.ops_task_add("item 2", "lane", gate="g", now=now)
    src.ops_task_next("a", ".40", now=now)
    src.ops_heartbeat("a", "q1", now=now)
    src.ops_observe(".40", [{"pid": 4, "cmd": "x"}], 50, now=now)
    routes = {"/api/schedule": src.ops_schedule(now=now, hours=336), "/api/tasks": src.ops_tasks(), "/api/status": {},
              "/api/inbox": [{"id": 3, "item": "q1", "machine": ".40", "at": now, "text": "hi", "read": None}]}
    seen = []

    class Opener:
        def open(self, req, timeout=None):
            assert req.get_method() == "GET"
            assert "read=" not in req.full_url and "/api/wait" not in req.full_url
            seen.append(req.full_url)
            url = urllib.request.urlparse(req.full_url)
            if url.path == "/api/inbox" and url.query != "agent=a":
                return Resp([])
            return Resp(routes[url.path])

    snap = fetch_snapshot("http://board.test", Opener())
    counts = db.ops_import(snap)
    assert counts["claims"] == 7 and counts["waits"] == 1 and counts["tasks"] == 2
    assert db.ops_import(snap) == counts  # replaces, never appends
    assert [r[:5] for r in db.ops_active()] == [r[:5] for r in src.ops_active(now)]
    assert db.ops_claim_status(held)[1]["live"] and db.ops_claim_status(held)[1]["task"] == "live job"
    assert db.ops_wait_status(wid)[1]["position"] == 1
    assert db.ops_tasks()["open"] == src.ops_tasks()["open"]
    assert db.ops_inbox("a")[0]["text"] == "hi"
    # the queue head keeps its turn: the release hands the slot to b, and the next new claim id follows the imported max
    assert db.ops_release(held, "a", "imported release")[0] == 200
    assert db.ops_wait_status(wid)[1]["claim"]["id"] == 8
    assert all("/api/" in u for u in seen)
    src.close()


def test_tick_hands_an_expired_slot_to_the_waiting_long_poll(db):
    import asyncio
    from tq_arena.ops import Ops

    async def run():
        ops = Ops(SimpleNamespace(get_raw_store=lambda: db))
        ops.TICK_S = 0.05
        now = time.time()
        db.ops_claim(".20", "gpu", "a", "short", hours=0.1, now=now - 3600)   # already expired
        db._x("UPDATE ops_claims SET expires = ? WHERE id = 1", [now + 0.3])  # ...in 0.3 s
        wid = db.ops_wait(".20", "gpu", "b", "next", now=now)[1]["wait"]
        tick = ops.start()
        try:
            code, body = await asyncio.wait_for(ops.wait_poll(wid, 10), 5)
        finally:
            tick.cancel()
        return code, body

    code, body = run_async(run())
    assert code == 200 and body["claim"]["id"] == 2


def test_tick_survives_a_failed_round(db):
    import asyncio
    from tq_arena.ops import Ops
    calls = []

    def grant():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("db hiccup")
        return []

    async def run():
        ops = Ops(SimpleNamespace(get_raw_store=lambda: SimpleNamespace(ops_grant=grant)))
        ops.TICK_S = 0.02
        tick = ops.start()
        await asyncio.sleep(0.2)
        alive = not tick.done()
        tick.cancel()
        return alive

    assert run_async(run()) and len(calls) >= 2


def run_async(coro):
    import asyncio
    return asyncio.run(coro)


# ---- dispatcher (cases ported from reference board test_slots.py Dispatcher) ----
from tq_arena import ops_dispatch as dsp


def obs(db, m, now, procs=(), util=0):
    db.ops_observe(m, list(procs), util, now=now)


def test_dispatch_idle_only_after_15_min_and_only_on_machines_fillers_name(db):
    t = 10000.0
    cfg = {".20": {"enabled": False}}  # .10 has no fillers.json entry, so it is never watched
    for m in (".20", ".10"):
        obs(db, m, t)
    assert dsp.dispatch(db, cfg, now=t) == {".20": "busy"}
    for m in (".20", ".10"):
        obs(db, m, t + 960)
    assert dsp.dispatch(db, cfg, now=t + 960) == {".20": "no filler"}


def test_dispatch_notice_then_handoff_to_any(db):
    t = 10000.0
    db.ops_task_add("bench", "lane", owner="codex", need_machine="3090", gate="g")
    obs(db, ".20", t); dsp.dispatch(db, {}, now=t, machines=(".20",))
    obs(db, ".20", t + 960)
    assert dsp.dispatch(db, {}, now=t + 960, machines=(".20",))[".20"] == "notified"
    assert [(n["item"], n["read"]) for n in db.ops_inbox("codex")] == [("q1", None)]
    obs(db, ".20", t + 1500)
    assert dsp.dispatch(db, {}, now=t + 1500, machines=(".20",))[".20"] == "waiting"
    obs(db, ".20", t + 960 + 1860)
    assert dsp.dispatch(db, {}, now=t + 960 + 1860, machines=(".20",))[".20"] == "handed off"
    assert db._task("q1")["owner"] == "any"
    db.ops_inbox("codex", mark_read=True)
    assert db.ops_inbox("codex")[0]["read"] is not None


def test_dispatch_filler_started_once_and_dry_run_never_runs(db):
    t = 10000.0
    calls, running = [], {"v": False}

    class R:
        def __init__(self, rc):
            self.returncode, self.stdout, self.stderr = rc, "", ""

    def runner(cmd, **k):
        calls.append(cmd[-1])
        if cmd[-1] == "check":
            return R(0 if running["v"] else 1)
        running["v"] = True
        return R(0)

    cfg = {".40": {"enabled": True, "cmd": "start", "check": "check", "ssh": "worker@gpu-55"}}
    obs(db, ".40", t); dsp.dispatch(db, cfg, now=t, machines=(".40",))
    obs(db, ".40", t + 960)
    assert dsp.dispatch(db, cfg, now=t + 960, machines=(".40",), runner=runner, dry_run=True)[".40"] == "filler dry run"
    assert calls == []
    assert dsp.dispatch(db, cfg, now=t + 960, machines=(".40",), runner=runner)[".40"] == "filler started"
    obs(db, ".40", t + 1260)
    assert dsp.dispatch(db, cfg, now=t + 1260, machines=(".40",), runner=runner)[".40"] == "filler already running"
    assert calls.count("start") == 1
    assert dsp.run_filler({".40": {"enabled": False, "cmd": "start"}}, ".40", runner) == "no filler"
    assert dsp.run_filler({".40": {"enabled": True, "cmd": "start"}}, ".40", runner) == "filler has no ssh target"


def test_dispatch_claimed_box_is_busy_and_status_block_written(db):
    t = 10000.0
    db.ops_claim(".30", "gpu", "a", "x", now=t)
    obs(db, ".30", t); obs(db, ".30", t + 2000)
    assert dsp.dispatch(db, {}, now=t + 2000, machines=(".30",)) == {".30": "busy"}
    assert "idle_minutes" in db.ops_status()
    assert dsp.dispatch(db, {}, now=t + 2100, machines=(".30",)) == {".30": "busy"}
    assert len(db._x("SELECT 1 FROM ops_dispatch_log WHERE action = 'status'")) == 1   # hourly, not per run


# ---- one-off history copy from the board's SQLite file ----
def load_slots():
    import importlib.util
    import os
    from pathlib import Path
    path = Path(os.environ.get("OPS_SLOTS_PY") or next(Path.home().glob("code/*/slots/slots.py"), "slots.py"))
    if not path.is_file():
        pytest.skip("needs reference board slots.py")
    spec = importlib.util.spec_from_file_location("ref_slots", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_history_copy_brings_everything_and_ids_continue(db, tmp_path):
    import hashlib
    from tq_arena.ops_history import read_sqlite
    slots_ref = load_slots()
    path = tmp_path / "slots.sqlite3"
    ref = slots_ref.db_open(str(path))
    now = time.time()
    first, second, third = list(slots_ref.MACHINES)[1:4]
    for k in range(30):  # more than the 20 done items and 30 history rows the GET API shows
        tid = slots_ref.task_add(ref, f"item {k}", "lane", gate="g", now=now - 9000 + k)[1]["id"]
        slots_ref.task_next(ref, "a", second, now=now - 9000 + k)
        slots_ref.task_done(ref, tid, "a", f"result {k}", now=now - 9000 + k)
    slots_ref.task_add(ref, "open item", "lane", gate="g", owner="b", now=now)
    held = slots_ref.claim(ref, first, "gpu", "a", "live", now=now)[1]["id"]
    w1 = slots_ref.wait(ref, first, "gpu", "b", "first", now=now - 50)[1]["wait"]
    w2 = slots_ref.wait(ref, first, "gpu", "c", "second", now=now - 40)[1]["wait"]
    slots_ref.cancel(ref, w2, "c")
    for k in range(20):
        slots_ref.observe(ref, third, [{"pid": 1, "cmd": "bench"}], 90, now=now - 2400 + 120 * k)
    # the dispatcher's tables, as dispatch.ensure() creates them
    ref.executescript("create table if not exists idle (machine text primary key, since real);"
                      "create table if not exists notices (id integer primary key, agent text not null, item text not null, machine text not null, at real not null, text text not null, read real);"
                      "create table if not exists dispatch_log (id integer primary key, at real not null, machine text, action text, detail text);")
    ref.execute("insert into notices (agent, item, machine, at, text) values ('b', 'q31', ?, ?, 'idle box')", (first, now))
    ref.execute("insert into dispatch_log (at, machine, action, detail) values (?, null, 'status', '{\"at\": 1}')", (now,))
    ref.close()
    db.ops_set_machines([(n, d, "") for n, d in slots_ref.MACHINES.items()])  # the same list as the reference board
    before = hashlib.sha256(path.read_bytes()).hexdigest()
    counts = db.ops_copy_history(read_sqlite(path))
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before   # read-only
    assert counts["tasks"] == 31 and counts["claims"] == 31 and counts["waits"] == 2 and counts["obs_log"] == 20
    ref = slots_ref.db_open(str(path))
    assert db.ops_tasks(include_done=100)["done"] == slots_ref.tasks(ref, include_done=100)["done"]
    assert db.ops_schedule(now=now, hours=24) == slots_ref.schedule(ref, now=now, hours=24)
    assert db.ops_usage(hours=2, now=now) == slots_ref.usage(ref, hours=2, now=now)
    assert db._x("SELECT created FROM ops_waits WHERE id = ?", [w1])[0][0] == now - 50
    assert db.ops_inbox("b")[0]["text"] == "idle box" and db.ops_status() == {"at": 1}
    # new ids continue after the board's: no reuse of a done item's or an old claim's id
    assert db.ops_task_add("new", "lane", gate="g")[1]["id"] == "q32"
    assert db.ops_release(held, "a", "copied claim released")[0] == 200
    assert db.ops_wait_status(w1)[1]["claim"]["id"] == 32
    ref.close()


def test_drift_compare_lists_claims_items_and_queues(db, tmp_path):
    from tq_arena.ops_drift import compare
    now = time.time()
    db.ops_claim(".20", "gpu", "a", "x", now=now)
    db.ops_task_add("item", "lane", gate="g")
    snap = lambda st: {"slots": [dict(zip(("id", "machine", "resource", "holder", "task", "claimed", "expires"), r)) for r in st.ops_active()],
                       "tasks": st.ops_tasks(), "schedule": st.ops_schedule()}
    live = snap(db)
    assert compare(live, snap(db)) == []
    db.ops_claim(".30", "gpu", "b", "after the import", now=now)
    db.ops_wait(".20", "gpu", "c", "queued", now=now)
    db.ops_task_next("a", ".40")
    diffs = compare(snap(db), live)
    assert "claim #2: live only (.30 gpu b: after the import)" in diffs
    assert any(d.startswith("item q1: state live 'running' shadow 'queued'") for d in diffs)
    assert any("queue live [(1, 'c', False)] / shadow []" in d for d in diffs)

    changed = snap(db)
    assert db.ops_add_machine("new-box", "Fresh GPU")[0] == 201
    added = snap(db)
    assert "slot new-box gpu: live only" in compare(added, changed)
    assert "slot new-box gpu: shadow only" in compare(changed, added)


# ---- machines: a fresh install starts empty; a seed file fills it once ----
def test_fresh_install_has_no_machines(tmp_path, monkeypatch):
    monkeypatch.delenv("TQ_ARENA_OPS_SEED", raising=False)
    store = DuckDBStore(tmp_path / "arena.duckdb")
    try:
        assert store.ops_machines() == [] and store.ops_schedule()["slots"] == []
        assert store.ops_claim(".20", "gpu", "a", "x")[0] == 400
    finally:
        store.close()


def test_seed_loads_once_and_never_over_user_edits(tmp_path, monkeypatch):
    seed = tmp_path / "machines.json"
    seed.write_text(json.dumps({"machines": [{"name": "box-a", "desc": "3090"}, {"name": "box-b", "desc": "GB10"}],
                                "host_names": ["boxhost"]}))
    monkeypatch.setenv("TQ_ARENA_OPS_SEED", str(seed))
    store = DuckDBStore(tmp_path / "arena.duckdb")
    assert [m for m, _ in store.ops_machines()] == ["box-a", "box-b"]
    assert store._kind("box-b") == "gb10"
    assert store.ops_claim("box-a", "gpu", "boxhost", "x")[0] == 400   # a seeded host name is not a holder
    assert store.ops_add_machine("box-c", "Mac")[0] == 201
    assert store.ops_add_machine("box-c")[0] == 409
    assert store.ops_add_machine("bad name")[0] == 400
    store.ops_set_machines([])                                           # the owner clears the list
    store.close()
    seed.write_text(json.dumps({"machines": [{"name": "box-z"}]}))
    store = DuckDBStore(tmp_path / "arena.duckdb")
    try:
        assert store.ops_machines() == []                                # the seed is not applied a second time
    finally:
        store.close()


def test_bad_seed_file_is_refused(tmp_path, monkeypatch):
    seed = tmp_path / "machines.json"
    seed.write_text(json.dumps({"machines": "box-a"}))
    monkeypatch.setenv("TQ_ARENA_OPS_SEED", str(seed))
    with pytest.raises(ValueError, match="expected"):
        DuckDBStore(tmp_path / "arena.duckdb")


def test_seed_from_a_board_schedule_keeps_machines_only():
    from tq_arena.ops_import import seed_from_schedule
    sched = {"slots": [{"machine": ".20", "desc": "3090 box", "resource": r, "state": "held", "holder": "a"} for r in ("gpu", "cpu")]}
    assert seed_from_schedule(sched, {"devbox"}) == {"machines": [{"name": ".20", "desc": "3090 box", "kind": "3090"}], "host_names": ["devbox"]}
