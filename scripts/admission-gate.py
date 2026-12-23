"""Live gate for per-engine admission.

Runs against a running Arena whose engine `--engine-id` is a real multi-slot server (tqserve --np N).
Arms change only the engine's `parallel` setting through /api/config:
  serial  parallel=1   (the old one-call-at-a-time lock)
  naive   parallel=64  (no Arena gating: every call goes to the engine's own FIFO queue)
  slots   no setting   (probed GET /admin/slots; task work keeps the last slot for the human)
Measures: wall time of a fixed N-agent Room turn, and chat TTFT while two 3-agent Rooms load the engine.
"""
import argparse
import json
import statistics
import time
import uuid
from pathlib import Path

import httpx

AGENT_PROMPT = "Give three concrete risks of running several AI agents on one GPU, one short line each."
CHAT_PROMPT = "In one sentence, what is a hash map?"
LOAD_PROMPT = "Write a detailed 800-word technical essay on how GPU inference servers batch several requests. Do not stop early."


class Gate:
    def __init__(self, url, engine_id, out):
        self.url, self.engine_id, self.out = url.rstrip("/"), engine_id, out
        self.c = httpx.Client(timeout=60)
        self.profiles = []
        self.rows = []

    def api(self, method, path, body=None):
        r = self.c.request(method, self.url + path, json=body)
        r.raise_for_status()
        return r.json()

    def set_parallel(self, value):
        cfg = self.api("GET", "/api/config")
        eng = next(e for e in cfg["engines"] if e["id"] == self.engine_id)
        eng.pop("parallel", None)
        if value is not None:
            eng["parallel"] = value
        self.api("PUT", "/api/config", cfg)

    def profile(self, i):
        while len(self.profiles) <= i:
            p = self.api("POST", "/api/profiles", {"engine": self.engine_id, "model": "", "name": f"gate-agent{len(self.profiles)}-{uuid.uuid4().hex[:6]}",
                                                    "params": {"temperature": 0, "seed": 1}})
            self.profiles.append(p["id"])
        return self.profiles[i]

    def room(self, n, max_tokens):
        rid = self.api("POST", "/api/rooms", {"settings": {"speakers": n, "reply_limit": 0, "anti_echo": False}})["id"]
        for i in range(n):
            self.api("POST", f"/api/rooms/{rid}/participants", {"slug": f"agent{i}", "profile_id": self.profile(i), "role": "worker",
                                                                 "budget": {"max_tokens": max_tokens, "cooldown": 0}})
        return rid

    def wait(self, rid, limit=900):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            r = self.api("GET", f"/api/rooms/{rid}")
            if not r["running"]:
                return r
            time.sleep(.05)
        raise RuntimeError("room did not finish")

    def room_turn(self, arm, n, max_tokens, rep):
        rid = self.room(n, max_tokens)
        t0 = time.perf_counter()
        self.api("POST", f"/api/rooms/{rid}/messages", {"content": "@all " + AGENT_PROMPT})
        r = self.wait(rid)
        wall = time.perf_counter() - t0
        replies = [m for m in r["messages"] if m["author"] != "human"]
        tokens = sum((m.get("metrics") or {}).get("completion_tokens") or 0 for m in replies)
        row = {"test": f"room{n}", "arm": arm, "rep": rep, "wall_s": round(wall, 3), "completion_tokens": tokens,
               "total_tok_s": round(tokens / wall, 1) if wall else None,
               "queue_ms": [round((m.get("metrics") or {}).get("queue_ms") or 0) for m in replies],
               "status": [m.get("status") for m in replies]}
        self.api("DELETE", f"/api/rooms/{rid}")
        return row

    def chat_ttft(self):
        body = {"engine_id": self.engine_id, "model": "", "messages": [{"role": "user", "content": CHAT_PROMPT}], "params": {"max_tokens": 64, "temperature": 0},
                "tools": [], "session_id": "gate-" + uuid.uuid4().hex, "pane_id": "p", "request_id": uuid.uuid4().hex}
        t0 = time.perf_counter()
        first, metrics = None, {}
        with self.c.stream("POST", self.url + "/api/chat", json=body, timeout=900) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                if first is None and event["type"] in ("first_token", "content", "reasoning"):
                    first = (time.perf_counter() - t0) * 1000
                if event["type"] == "done":
                    metrics = event.get("metrics") or {}
        return first, metrics

    def ttft_under_load(self, arm, rep, settle):
        rooms = [self.room(3, 1024) for _ in range(2)]
        for rid in rooms:
            self.api("POST", f"/api/rooms/{rid}/messages", {"content": "@all " + LOAD_PROMPT})
        time.sleep(settle)
        busy = [r["running"] for r in (self.api("GET", f"/api/rooms/{rid}") for rid in rooms)]
        admission = self.api("GET", "/api/admission")["engines"]
        ttft, metrics = self.chat_ttft()
        for rid in rooms:
            self.api("POST", f"/api/rooms/{rid}/stop")
            self.wait(rid)
            self.api("DELETE", f"/api/rooms/{rid}")
        return {"test": "ttft_load", "arm": arm, "rep": rep, "client_ttft_ms": round(ttft), "arena_ttft_ms": metrics.get("ttft_ms"),
                "load_rooms_running": busy, "admission": admission}

    def record(self, row):
        print(json.dumps(row), flush=True)
        self.rows.append(row)
        with (self.out / "rows.jsonl").open("a") as f:
            f.write(json.dumps(row) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arena", default="http://127.0.0.1:7871")
    ap.add_argument("--engine-id", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--settle", type=float, default=3.0)
    ap.add_argument("--only", choices=("all", "rooms", "ttft"), default="all")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    g = Gate(a.arena, a.engine_id, out)
    arms = {"serial": 1, "naive": 64, "slots": None}
    g.set_parallel(None)
    g.record({"test": "admission", "status": g.api("GET", "/api/admission")})
    g.chat_ttft()  # warm-up, dropped
    for rep in range(a.reps):
        g.set_parallel(None)
        ttft, _ = g.chat_ttft()
        g.record({"test": "ttft_idle", "arm": "idle", "rep": rep, "client_ttft_ms": round(ttft)})
        order = ["serial", "slots"] if rep % 2 == 0 else ["slots", "serial"]
        for arm in order if a.only != "ttft" else []:
            g.set_parallel(arms[arm])
            for n in (3, 4):
                g.record(g.room_turn(arm, n, 256, rep))
        for arm in (["serial", "naive", "slots"] if rep % 2 == 0 else ["slots", "naive", "serial"]) if a.only != "rooms" else []:
            g.set_parallel(arms[arm])
            g.record(g.ttft_under_load(arm, rep, a.settle))
    g.set_parallel(None)
    summary = {}
    for row in g.rows:
        if "arm" not in row:
            continue
        key = row["test"] + "/" + row["arm"]
        value = row.get("wall_s") or row.get("client_ttft_ms")
        summary.setdefault(key, []).append(value)
    summary = {k: {"median": statistics.median(v), "values": v} for k, v in sorted(summary.items())}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
