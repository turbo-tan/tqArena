"""The agents' real `slot` and `task` CLIs against tqArena Ops and against the reference board (slots.py),
both started here on loopback with empty databases: the same command script must print the same output and exit codes.
Nothing here talks to the live board; every CLI environment is built from scratch with a loopback SLOT_BOARD.

Paths: OPS_SLOTS_PY (default ~/code/*/slots/slots.py), OPS_SLOT_CLI / OPS_TASK_CLI (default ~/bin/slot, ~/bin/task).
Set OPS_COMPAT_TRANSCRIPT=<file> to keep the normalised transcript."""
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from conftest import ROOT, free_port

HOME = Path.home()
SLOTS_PY = Path(os.environ.get("OPS_SLOTS_PY") or next(HOME.glob("code/*/slots/slots.py"), "slots.py"))
SLOT = Path(os.environ.get("OPS_SLOT_CLI", HOME / "bin/slot"))
TASK = Path(os.environ.get("OPS_TASK_CLI", HOME / "bin/task"))
HOLDER, OTHER = "arena-compat-test", "arena-compat-test-b"

pytestmark = pytest.mark.skipif(not (SLOTS_PY.is_file() and SLOT.is_file() and TASK.is_file()),
                                reason="needs the reference slots.py and the slot / task CLIs")


def wait_up(base, proc):
    for _ in range(200):
        if proc.poll() is not None:
            raise RuntimeError(f"server exited with {proc.returncode}")
        try:
            if httpx.get(base + "/api/slots", timeout=1, trust_env=False).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise RuntimeError("server did not start")


def stop(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def start_reference(tmp):
    port = free_port()
    proc = subprocess.Popen([sys.executable, str(SLOTS_PY), "serve", "--db", str(tmp / "ref.sqlite3"), "--host", "127.0.0.1",
                             "--port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    base = f"http://127.0.0.1:{port}"
    wait_up(base, proc)
    return base, proc


def reference():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ref_slots_seed", SLOTS_PY)
    ref = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ref)
    return ref


def real(arg):
    """The script's made-up names stand for the reference board's own machines (in its order) and host names."""
    ref = reference()
    names = dict(zip((".10", ".20", ".30", ".40", ".50"), ref.MACHINES))
    hosts = sorted(ref.HOSTS)
    names.update({"a-host": hosts[0], "user@a-host": f"user@{hosts[-1]}"})
    return names.get(arg, arg)


def reference_seed():
    """The reference board's machine list and host names, as an Ops seed file (a fresh Arena has no machines)."""
    ref = reference()
    return {"machines": [{"name": n, "desc": d} for n, d in ref.MACHINES.items()], "host_names": sorted(ref.HOSTS)}


def start_arena(tmp, extra=None):
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "ops-machines.json").write_text(json.dumps(reference_seed()))
    port = free_port()
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    env.update(TQ_ARENA_DATA_DIR=str(tmp), TQ_ARENA_OPS="1", **(extra or {}))
    log = open(tmp / "arena.log", "w")
    proc = subprocess.Popen([sys.executable, "-c", "from tq_arena.server import main; main()", "--host", "127.0.0.1", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    wait_up(base, proc)
    return base, proc


def cli_env(board, holder, home):
    assert board.startswith("http://127.0.0.1:"), board  # never the live board
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "SLOT_BOARD": board, "SLOT_HOLDER": holder,
            "NO_PROXY": "*", "no_proxy": "*", "LANG": "C.UTF-8", "TZ": os.environ.get("TZ", "")}


DATE = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d")
DOW = re.compile(r"\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d\d:\d\d\b")
EPOCH = re.compile(r"\b1\d{9}(\.\d+)?\b")


def norm(text):
    text = re.sub(r"\(e\.g\. [^)]*\)", "(e.g. ...)", text)  # example names are each board's own
    return EPOCH.sub("<T>", DOW.sub("<DOW>", DATE.sub("<DATE>", text)))


class Board:
    def __init__(self, base, home):
        self.base, self.home, self.log = base, home, []

    def run(self, cli, *args, holder=HOLDER):
        args, holder = [real(a) for a in args], real(holder)
        r = subprocess.run(["bash", str(cli), *args], env=cli_env(self.base, holder, self.home), capture_output=True, text=True, timeout=60)
        self.log.append({"cmd": f"{holder} {cli.name} " + " ".join(args), "rc": r.returncode, "out": norm(r.stdout), "err": norm(r.stderr)})
        return r

    def spawn(self, cli, *args, holder=HOLDER):
        args = [real(a) for a in args]
        return subprocess.Popen(["bash", str(cli), *args], env=cli_env(self.base, holder, self.home), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)

    def collect(self, proc, label):
        out, err = proc.communicate(timeout=60)
        self.log.append({"cmd": label, "rc": proc.returncode, "out": norm(out), "err": norm(err)})

    def get(self, path):
        return httpx.get(self.base + path, timeout=10, trust_env=False)


def script(b):
    """One fixed session of agent commands; returns nothing, every step is in b.log."""
    b.run(SLOT, "list")
    b.run(SLOT, "claim", ".20", "gpu", "compat suite", "2")
    b.run(SLOT, "claim", ".20", "gpu", "jump the slot", holder=OTHER)
    b.run(SLOT, "claim", ".20", "cpu", "compat build", "1")
    b.run(SLOT, "check", "1")
    b.run(SLOT, "renew", "1", "3")
    b.run(SLOT, "renew", "1", "3", holder=OTHER)
    waiter = b.spawn(SLOT, "claim", "--wait", ".20", "gpu", "queued compat job", "1", holder=OTHER)
    for _ in range(100):  # until the wait is on the board
        if b.get("/api/schedule").json()["slots"][2]["queue"]:
            break
        time.sleep(0.1)
    b.run(SLOT, "waiting", "1")
    b.run(SLOT, "list")
    b.run(SLOT, "claim", ".20", "gpu", "plain claim on a queued slot", holder="arena-compat-test-c")
    b.run(SLOT, "release", "1", "compat: 1 claim, 1 wait, ok")
    b.collect(waiter, f"{OTHER} slot claim --wait .20 gpu (blocked until release)")
    b.run(SLOT, "check", "1")
    b.run(SLOT, "check", "3")
    b.run(SLOT, "list")
    b.run(SLOT, "release", "3", "done", holder=OTHER)
    b.run(SLOT, "release", "2", "")
    b.run(SLOT, "release", "999", "nothing")
    b.run(SLOT, "check", "999")
    b.run(SLOT, "claim", ".20", "gpu", "host as holder", holder="a-host")
    b.run(SLOT, "claim", ".20", "gpu", "user@host as holder", holder="user@a-host")
    b.run(SLOT, "claim", ".12", "gpu", "unknown machine")
    b.run(SLOT, "claim", ".20", "tpu", "unknown resource")
    b.run(SLOT, "cancel", "999")
    b.run(SLOT, "bump", "999")
    b.run(SLOT, "claim", "--owner", ".40", "gpu", "bad flag order")
    b.run(SLOT)
    # an owner-asked wait goes ahead of a normal one; bump and cancel
    b.run(SLOT, "claim", ".40", "gpu", "holder of .40", "1")
    w1 = b.spawn(SLOT, "claim", "--wait", ".40", "gpu", "normal wait", "1", holder=OTHER)
    for _ in range(100):
        if b.get("/api/schedule").json()["slots"][6]["queue"]:
            break
        time.sleep(0.1)
    b.run(SLOT, "bump", "2")
    b.run(SLOT, "list")
    b.run(SLOT, "cancel", "2", holder=OTHER)
    b.collect(w1, f"{OTHER} slot claim --wait .40 gpu (cancelled)")
    b.run(SLOT, "release", "4", "done: 1 wait bumped, 1 cancelled")
    # the watcher reports unclaimed GPU work on .50 (loopback only): a plain claim is refused, --adopt takes it over
    r = httpx.post(b.base + "/api/observe", json={"machine": real(".50"), "procs": [{"pid": 42, "mem_mb": 900, "user": "dev",
                   "cmd": "python bench.py"}], "util": 80, "services": [], "reachable": True}, timeout=10, trust_env=False)
    b.log.append({"cmd": "POST /api/observe", "rc": r.status_code, "out": norm(r.text), "err": ""})
    b.run(SLOT, "claim", ".50", "gpu", "on a busy gpu", "1")
    b.run(SLOT, "claim", "--adopt", ".50", "gpu", "my own bench", "1")
    b.run(SLOT, "list")
    b.run(SLOT, "release", "5", "bench adopted and released")
    # work queue
    b.run(TASK, "list")
    b.run(TASK, "add", "compat item one", "compat-lane", "done when the CLI matches", "--res", "gpu", "--on", "3090", "--p", "1")
    b.run(TASK, "add", "compat item two | piped", "compat-lane", "gate two", "--res", "cpu", "--on", "any", "--hours", "3", "--p", "3",
          "--owner", HOLDER)
    b.run(TASK, "add", "bad", "lane", "gate", "--on", "tpu")
    b.run(TASK, "add", "no gate", "lane", "")
    b.run(TASK, "list")
    b.run(TASK, "board")
    b.run(TASK, "next", ".30")
    b.run(TASK, "next", ".20")
    b.run(TASK, "next", ".20", holder=OTHER)
    b.run(TASK, "heartbeat", "running compat item one")
    b.run(TASK, "done", "q1", "wrong agent", holder=OTHER)
    b.run(TASK, "done", "q1", "done")
    b.run(TASK, "next", ".30")
    b.run(TASK, "block", "q2", "needs the owner's key")
    b.run(TASK, "requeue", "q2")
    b.run(TASK, "requeue", "q2")
    b.run(TASK, "next", ".30")
    b.run(TASK, "done", "2", "ctest 125/125, gate passed", "results/compat.md")
    b.run(TASK, "list")
    b.run(TASK, "board")
    b.run(TASK, "inbox")
    b.run(TASK, "heartbeat")
    b.run(TASK)
    for path in ("/api/slots", "/api/tasks", "/api/schedule", "/api/schedule?hours=24", "/api/claim?id=6",
                 "/api/wait?id=1&timeout=1", "/api/wait?id=99&timeout=1", "/api/inbox?agent=" + HOLDER, "/api/status", "/api/usage?hours=2"):
        r = b.get(path)
        b.log.append({"cmd": "GET " + path, "rc": r.status_code, "out": norm(r.text), "err": r.headers.get("content-type", "")})


def test_cli_output_matches_reference_board(tmp_path):
    ref_base, ref = start_reference(tmp_path)
    (tmp_path / "arena").mkdir()
    arena_base, arena = start_arena(tmp_path / "arena")
    try:
        want, got = Board(ref_base, tmp_path), Board(arena_base, tmp_path)
        script(want)
        script(got)
    finally:
        stop(arena)
        stop(ref)
    if os.environ.get("OPS_COMPAT_TRANSCRIPT"):
        Path(os.environ["OPS_COMPAT_TRANSCRIPT"]).write_text(json.dumps({"reference": want.log, "arena": got.log}, indent=1))
    assert len(want.log) == len(got.log)
    diffs = [(w["cmd"], w, g) for w, g in zip(want.log, got.log) if w != g]
    assert not diffs, json.dumps(diffs[:3], indent=1)
    assert sum(1 for s in got.log if s["rc"] not in (0, 200)) >= 10  # the script exercises refusals, not only the happy path


def test_import_from_reference_board_reproduces_its_state(tmp_path):
    ref_base, ref = start_reference(tmp_path)
    try:
        b = Board(ref_base, tmp_path)
        b.run(SLOT, "claim", ".20", "gpu", "held job", "2")
        b.run(SLOT, "claim", ".30", "cpu", "short job", "1")
        b.run(SLOT, "release", "2", "cpu done")
        waiter = b.spawn(SLOT, "claim", "--wait", ".20", "gpu", "waiting job", "1", holder=OTHER)
        for _ in range(100):
            if b.get("/api/schedule").json()["slots"][2]["queue"]:
                break
            time.sleep(0.1)
        b.run(TASK, "add", "imported item", "lane", "gate", "--on", "gb10")
        b.run(TASK, "add", "imported item 2", "lane", "gate", "--res", "cpu")
        b.run(TASK, "next", ".40")
        b.run(TASK, "heartbeat", "imported work")
        ref_state = {p: b.get(p).json() for p in ("/api/slots", "/api/tasks")}
        ref_sched = b.get("/api/schedule").json()
        subprocess.run([sys.executable, "-m", "tq_arena.ops_import", "--from", ref_base, "--data-dir", str(tmp_path / "arena")],
                       cwd=ROOT, check=True, capture_output=True, timeout=60)
        waiter.send_signal(signal.SIGKILL)  # leave the reference wait open; it is a snapshot from here on
        waiter.wait()
    finally:
        stop(ref)
    arena_base, arena = start_arena(tmp_path / "arena")
    try:
        a = Board(arena_base, tmp_path)
        assert {p: a.get(p).json() for p in ("/api/slots", "/api/tasks")} == ref_state
        sched = a.get("/api/schedule").json()
        strip = lambda s: [{k: v for k, v in r.items() if k not in ("watch",)} for r in s["slots"]]
        assert strip(sched) == strip(ref_sched)
        assert sched["history"] == ref_sched["history"]
        # agents keep their claim ids, and the queue head still gets the slot on release
        assert a.run(SLOT, "release", "1", "imported claim released on Arena").returncode == 0
        assert a.get("/api/wait?id=1&timeout=1").json()["claim"]["id"] == 4
    finally:
        stop(arena)


def test_ops_routes_are_off_by_default_and_behind_the_vault(tmp_path):
    for name in ("off", "locked", "open"):
        (tmp_path / name).mkdir()
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    for name in ("locked", "open"):
        subprocess.run([sys.executable, "-c", "from tq_arena.server import vault, DEFAULT_CONFIG; "
                        "vault.setup('owner', 'compat-test-password-1', DEFAULT_CONFIG)"],
                       cwd=ROOT, env=dict(env, TQ_ARENA_DATA_DIR=str(tmp_path / name)), check=True, timeout=60)
    # off: no TQ_ARENA_OPS, no routes
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-c", "from tq_arena.server import main; main()", "--port", str(port)], cwd=ROOT,
                            env=dict(env, TQ_ARENA_DATA_DIR=str(tmp_path / "off")), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(200):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1, trust_env=False).status_code:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        assert httpx.get(f"http://127.0.0.1:{port}/api/slots", trust_env=False).status_code == 404
    finally:
        stop(proc)
    # vault configured, ops on but not opened: the CLIs (no login) are refused
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-c", "from tq_arena.server import main; main()", "--port", str(port)], cwd=ROOT,
                            env=dict(env, TQ_ARENA_DATA_DIR=str(tmp_path / "locked"), TQ_ARENA_OPS="1"),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(200):
            try:
                if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1, trust_env=False).status_code:
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        assert httpx.get(f"http://127.0.0.1:{port}/api/slots", trust_env=False).status_code == 401
        assert httpx.post(f"http://127.0.0.1:{port}/api/claim", json={}, trust_env=False).status_code == 401
    finally:
        stop(proc)
    # TQ_ARENA_OPS_OPEN=1: only the ops routes open up; the rest of Arena still needs the login
    base, proc = start_arena(tmp_path / "open", {"TQ_ARENA_OPS_OPEN": "1"})
    try:
        b = Board(base, tmp_path)
        assert b.run(SLOT, "claim", ".20", "gpu", "open board", "1").returncode == 0
        assert b.run(TASK, "list").returncode == 0
        assert httpx.get(base + "/api/config", trust_env=False).status_code == 401
        assert httpx.post(base + "/api/observe", json={"machine": ".20"}, trust_env=False).status_code == 200  # loopback watcher
    finally:
        stop(proc)
