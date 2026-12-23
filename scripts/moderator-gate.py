"""Evaluate the configured decision model on an independently labelled holdout.

Credentials come from TQ_ARENA_GATE_USER/PASSWORD; labels are never manufactured.
No configuration changes or automatic promotion occur.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import time

import httpx


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--suite", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--min-accuracy", type=float, default=0.95)
    parser.add_argument("--max-p95-ms", type=float, default=1000)
    args = parser.parse_args()
    raw = args.suite.read_bytes()
    cases = [json.loads(line) for line in raw.splitlines() if line.strip()]
    if len(cases) < 500 or len({c["id"] for c in cases}) != len(cases):
        raise ValueError(
            "Require at least 500 unique independently labelled holdout cases"
        )
    for c in cases:
        ids = c["candidate_ids"]
        expected = c["acceptable_participant_ids"]
        if (
            c["action"] not in ("CONSULT", "FINALIZE")
            or not ids
            or not expected
            or not set(expected) <= set(ids)
        ):
            raise ValueError("Invalid eligible candidates/labels")
    args.output.mkdir(parents=True, exist_ok=True)
    rows = []
    with httpx.Client(base_url=args.url.rstrip("/"), timeout=10) as client:
        r = client.post(
            "/api/auth/login",
            json={
                "username": os.environ["TQ_ARENA_GATE_USER"],
                "password": os.environ["TQ_ARENA_GATE_PASSWORD"],
            },
        )
        r.raise_for_status()
        client.headers["X-Arena-CSRF"] = r.json()["csrf"]
        config = client.get("/api/moderator")
        config.raise_for_status()
        config = config.json()
        if config["backend"] == "rules":
            raise ValueError(
                "Configure a decision model explicitly before its promotion gate"
            )
        with (args.output / "decisions.jsonl").open("w") as log:
            for case in cases:
                start = time.perf_counter()
                r = client.post(
                    "/api/moderator/test",
                    json={k: case[k] for k in ("state", "candidate_ids", "action")},
                )
                r.raise_for_status()
                d = r.json()
                row = {
                    "id": case["id"],
                    "decision": d,
                    "wall_ms": (time.perf_counter() - start) * 1000,
                    "correct": d["action"] == case["action"]
                    and d["participant_id"] in case["acceptable_participant_ids"],
                }
                rows.append(row)
                log.write(json.dumps(row) + "\n")
                log.flush()
    ordered = sorted(r["wall_ms"] for r in rows)
    accuracy = statistics.mean(r["correct"] for r in rows)
    fallback = statistics.mean(r["decision"]["fallback"] for r in rows)
    p95 = ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]
    result = {
        "suite_sha256": hashlib.sha256(raw).hexdigest(),
        "count": len(rows),
        "accuracy": accuracy,
        "fallback_rate": fallback,
        "p95_ms": p95,
        "criteria": {
            "min_accuracy": args.min_accuracy,
            "max_p95_ms": args.max_p95_ms,
            "max_fallback_rate": 0.02,
        },
        "passed": accuracy >= args.min_accuracy
        and p95 <= args.max_p95_ms
        and fallback <= 0.02,
        "config": config,
        "automatic_promotion": False,
    }
    (args.output / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
