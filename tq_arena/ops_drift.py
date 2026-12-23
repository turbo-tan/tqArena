"""Drift between the live slots board and an Arena Ops shadow, through GET requests only (docs/ops-slots.md).

  uv run python -m tq_arena.ops_drift --live http://board-host:5003 --shadow http://127.0.0.1:5013

Prints one line per difference in live claims, work-queue items and the schedule (holder and queue per slot, latest
ended claims) and a summary; exit 1 when anything differs. Watcher samples are not compared: the two watchers sample at
different moments.
"""
import argparse
import json
import sys
import time

from .ops_import import ReadOnlyBoard

CLAIM_KEYS = ("machine", "resource", "holder", "task", "claimed", "expires")
TASK_KEYS = ("state", "owner", "agent", "slot_id", "priority", "title", "lane", "need_res", "need_machine",
             "est_hours", "gate", "reason", "result", "evidence", "created", "updated")


def fetch(base, opener=None):
    b = ReadOnlyBoard(base, opener)
    return {"slots": b.get("/api/slots"), "tasks": b.get("/api/tasks"), "schedule": b.get("/api/schedule")}


def compare(live, shadow):
    out = []
    lc, sc = ({c["id"]: c for c in x["slots"]} for x in (live, shadow))
    for cid in sorted(lc.keys() | sc.keys()):
        if cid not in sc:
            out.append(f"claim #{cid}: live only ({lc[cid]['machine']} {lc[cid]['resource']} {lc[cid]['holder']}: {lc[cid]['task'][:60]})")
        elif cid not in lc:
            out.append(f"claim #{cid}: shadow only ({sc[cid]['machine']} {sc[cid]['resource']} {sc[cid]['holder']}: {sc[cid]['task'][:60]})")
        else:
            out += [f"claim #{cid}: {k} live {lc[cid][k]!r} shadow {sc[cid][k]!r}" for k in CLAIM_KEYS if lc[cid][k] != sc[cid][k]]
    lt, st = ({t["id"]: t for t in x["tasks"]["open"] + x["tasks"]["done"]} for x in (live, shadow))
    for tid in sorted(lt.keys() | st.keys(), key=lambda t: int(t.lstrip("q"))):
        if tid not in st or tid not in lt:
            t = lt.get(tid) or st[tid]
            out.append(f"item {tid}: {'live' if tid in lt else 'shadow'} only ({t['state']}: {t['title'][:60]})")
        else:
            out += [f"item {tid}: {k} live {lt[tid][k]!r} shadow {st[tid][k]!r}" for k in TASK_KEYS if lt[tid][k] != st[tid][k]]
    ls, ss = ({(r["machine"], r["resource"]): r for r in x["schedule"]["slots"]} for x in (live, shadow))
    for key in sorted(ls.keys() | ss.keys()):
        if key not in ls or key not in ss:
            out.append(f"slot {key[0]} {key[1]}: {'live' if key in ls else 'shadow'} only")
            continue
        a, b = ls[key], ss[key]
        if (a["state"], a["id"], a["holder"]) != (b["state"], b["id"], b["holder"]):
            out.append(f"slot {key[0]} {key[1]}: live {a['state']} #{a['id']} {a['holder']} / shadow {b['state']} #{b['id']} {b['holder']}")
        qa, qb = ([(q["wait"], q["holder"], q["owner"]) for q in r.get("queue", [])] for r in (a, b))
        if qa != qb:
            out.append(f"slot {key[0]} {key[1]}: queue live {qa} / shadow {qb}")
    lh, sh = ({h["id"]: (h["note"], h["ended"]) for h in x["schedule"]["history"]} for x in (live, shadow))
    common = lh.keys() & sh.keys()
    out += [f"ended #{cid}: live {lh[cid][0]!r} shadow {sh[cid][0]!r}" for cid in sorted(common) if lh[cid] != sh[cid]]
    newest = max(common) if common else 0
    out += [f"ended #{cid}: {'live' if cid in lh else 'shadow'} only" for cid in sorted((lh.keys() ^ sh.keys())) if cid > newest]
    return out


def main():
    ap = argparse.ArgumentParser(description="Compare the live slots board with an Arena Ops shadow (GET only)")
    ap.add_argument("--live", required=True, help="the live board, e.g. http://board-host:5003")
    ap.add_argument("--shadow", default="http://127.0.0.1:5013")
    a = ap.parse_args()
    diffs = compare(fetch(a.live), fetch(a.shadow))
    for line in diffs:
        print(line)
    print(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "differences": len(diffs)}))
    sys.exit(1 if diffs else 0)


if __name__ == "__main__":
    main()
