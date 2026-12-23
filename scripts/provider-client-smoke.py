"""Run installed Pi/OpenCode against disposable Arena and a real HTTP fixture.

No hosted calls, owner config edits, GPU work, or client tool execution.
"""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "arena_fixtures", ROOT / "tests/conftest.py"
)
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


def main():
    import threading
    from http.server import ThreadingHTTPServer

    output = Path(os.environ.get("ARENA_SMOKE_OUT", "/tmp/arena-client-smoke"))
    output.mkdir(parents=True, exist_ok=True)
    engine = ThreadingHTTPServer(("127.0.0.1", 0), fixtures.EngineHandler)
    engine.requests = []
    engine.lock = threading.Lock()
    worker = threading.Thread(target=engine.serve_forever, daemon=True)
    worker.start()
    try:
        with tempfile.TemporaryDirectory(prefix="arena-clients-") as temp:
            temp = Path(temp)
            data = temp / "data"
            data.mkdir()
            project = temp / "project"
            project.mkdir()
            (project / "fixture.txt").write_text("Harmless client tool round trip\n")
            (data / "config.json").write_text(
                json.dumps(
                    {
                        "engines": [
                            {
                                "id": "fixture",
                                "name": "Fixture",
                                "base_url": f"http://127.0.0.1:{engine.server_port}/v1",
                                "model": "fixture-model",
                                "capabilities": {"tools": True},
                            }
                        ],
                        "mcp_servers": [],
                        "web_search": {"provider": "mock"},
                    }
                )
            )
            arena = fixtures.Arena(ROOT, data, engine).start()
            try:
                with httpx.Client(base_url=arena.url, timeout=20) as owner:
                    r = owner.post(
                        "/api/auth/setup",
                        json={
                            "username": "smoke",
                            "password": "smoke-only-password-2026",
                        },
                    )
                    r.raise_for_status()
                    owner.headers["X-Arena-CSRF"] = r.json()["csrf"]
                    p = owner.post(
                        "/api/profiles",
                        json={
                            "name": "Writer",
                            "engine": "fixture",
                            "model": "fixture-model",
                        },
                    ).json()
                    owner.put(
                        "/api/provider/config",
                        json={
                            "enabled": True,
                            "profile_ids": [p["id"]],
                            "context_limit": 262144,
                            "max_tokens": 16000,
                        },
                    ).raise_for_status()
                    owner.post(
                        "/api/provider/profiles/" + p["id"] + "/verify-tools"
                    ).raise_for_status()
                    key = owner.post(
                        "/api/provider/keys",
                        json={"name": "smoke", "scopes": ["infer", "connector"]},
                    ).json()["key"]
                    config = owner.get("/api/provider/export").json()
                    env = {
                        k: v
                        for k, v in os.environ.items()
                        if not any(
                            s in k.upper()
                            for s in ("API_KEY", "TOKEN", "SECRET", "PASSWORD")
                        )
                    }
                    env.update(
                        PWD=str(project),
                        TQ_ARENA_API_KEY=key,
                        TQ_ARENA_CONNECTOR_KEY=key,
                        TQ_ARENA_URL=arena.url,
                        OPENCODE_DISABLE_DEFAULT_PLUGINS="true",
                        OPENCODE_DISABLE_MODELS_FETCH="true",
                        XDG_CONFIG_HOME=str(temp / "config"),
                        XDG_DATA_HOME=str(temp / "share"),
                        XDG_CACHE_HOME=str(temp / "cache"),
                    )
                    results = {}
                    for client in ("pi", "opencode"):
                        binary = shutil.which(client)
                        if not binary:
                            raise RuntimeError(
                                "Install " + client + " for this explicit client gate"
                            )
                        if client == "pi":
                            agent = temp / "pi"
                            agent.mkdir()
                            (agent / "models.json").write_text(json.dumps(config["pi"]))
                            env["PI_CODING_AGENT_DIR"] = str(agent)
                            args = [
                                binary,
                                "--provider",
                                "tq-arena",
                                "--model",
                                "arena-auto",
                                "--thinking",
                                "off",
                                "--print",
                                "--no-session",
                                "--no-tools",
                                "--no-extensions",
                                "--no-skills",
                                "--system-prompt",
                                "You are a test assistant.",
                                "Reply with hello",
                            ]
                        else:
                            cfg = config["opencode"] | {
                                "$schema": "https://opencode.ai/config.json",
                                "enabled_providers": ["tq-arena"],
                                "model": "tq-arena/arena-auto",
                                "plugin": [str(ROOT / "plugins/opencode/tq-arena.ts")],
                                "permission": {"*": "deny", "read": "allow"},
                            }
                            (project / "opencode.json").write_text(json.dumps(cfg))
                            env["OPENCODE_CONFIG"] = str(project / "opencode.json")
                            args = [
                                binary,
                                "run",
                                "--print-logs",
                                "--log-level",
                                "DEBUG",
                                "--model",
                                "tq-arena/arena-auto",
                                "--format",
                                "json",
                                "Reply with hello",
                            ]
                        run = subprocess.run(
                            args,
                            cwd=project,
                            env=env,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            timeout=90,
                        )
                        text = run.stdout.replace(key, "[REDACTED]")
                        (output / (client + ".log")).write_text(text)
                        results[client] = {
                            "exit": run.returncode,
                            "output": bool("Fixture response" in text),
                        }
                        if run.returncode or not results[client]["output"]:
                            raise RuntimeError(
                                client
                                + " failed; inspect "
                                + str(output / (client + ".log"))
                            )
                        prompt = "CLIENT_READ_TOOL " + str(project / "fixture.txt")
                        if client == "pi":
                            tool_args = [a for a in args[:-1] if a != "--no-tools"] + [
                                "--tools",
                                "read",
                                prompt,
                            ]
                        else:
                            tool_args = args[:-1] + [prompt]
                        request_offset = len(engine.requests)
                        toolrun = subprocess.run(
                            tool_args,
                            cwd=project,
                            env=env,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            timeout=90,
                        )
                        (output / (client + "-tool.log")).write_text(
                            toolrun.stdout.replace(key, "[REDACTED]")
                        )
                        tool_results = [
                            m
                            for request in engine.requests[request_offset:]
                            for m in request["body"].get("messages", [])
                            if m.get("role") == "tool"
                            and "Harmless client tool round trip"
                            in str(m.get("content", ""))
                        ]
                        results[client]["tool_roundtrip"] = (
                            toolrun.returncode == 0 and bool(tool_results)
                        )
                        if not results[client]["tool_roundtrip"]:
                            raise RuntimeError(client + " tool handoff failed")
                    results["attached"] = bool(
                        owner.get("/api/client-sessions").json()["sessions"]
                    )
                    # Persistent native OpenCode process: exercise real SDK Send/Stop.
                    port = fixtures.free_port()
                    with (output / "opencode-serve.log").open("wb") as log:
                        native = subprocess.Popen(
                            [
                                shutil.which("opencode"),
                                "serve",
                                "--hostname",
                                "127.0.0.1",
                                "--port",
                                str(port),
                            ],
                            cwd=project,
                            env=env,
                            stdout=log,
                            stderr=subprocess.STDOUT,
                        )
                    try:
                        with httpx.Client(
                            base_url=f"http://127.0.0.1:{port}",
                            timeout=10,
                            params={"directory": str(project)},
                        ) as sdk:
                            for _ in range(100):
                                try:
                                    if sdk.get("/global/health").status_code == 200:
                                        break
                                except httpx.HTTPError:
                                    pass
                                time.sleep(0.1)
                            else:
                                raise RuntimeError(
                                    "Native OpenCode server did not start"
                                )
                            session = sdk.post(
                                "/session", json={"title": "Arena SDK command gate"}
                            )
                            session.raise_for_status()
                            native_id = session.json()["id"]
                            prompt = {
                                "model": {
                                    "providerID": "tq-arena",
                                    "modelID": "arena-auto",
                                },
                                "parts": [
                                    {"type": "text", "text": "hello attached session"}
                                ],
                            }
                            sdk.post(
                                "/session/" + native_id + "/prompt_async", json=prompt
                            ).raise_for_status()
                            for _ in range(150):
                                sessions = owner.get("/api/client-sessions").json()[
                                    "sessions"
                                ]
                                attached = next(
                                    (
                                        r
                                        for r in sessions
                                        if r["native_id"] == native_id
                                        and r["connected"]
                                        and r["status"] == "idle"
                                    ),
                                    None,
                                )
                                if attached:
                                    initial = owner.get(
                                        "/api/client-sessions/" + attached["id"]
                                    ).json()
                                    if any(
                                        m["role"] == "assistant"
                                        and "hello attached session" in m["content"]
                                        for m in initial["messages"]
                                    ):
                                        break
                                time.sleep(0.1)
                            else:
                                raise RuntimeError("Native idle session did not attach")
                            sid = attached["id"]
                            if os.environ.get("ARENA_RECORD_WALKTHROUGH") == "1":
                                from provider_walkthrough import record

                                record(arena.url, sid, native_id, sdk, output)

                            def wait_command(cid):
                                for _ in range(100):
                                    row = owner.get(
                                        "/api/client-sessions/" + sid
                                    ).json()
                                    command = next(
                                        c for c in row["commands"] if c["id"] == cid
                                    )
                                    if command["status"] not in ("queued", "sent"):
                                        return command, row
                                    time.sleep(0.1)
                                raise RuntimeError("SDK command was not acknowledged")

                            send = owner.post(
                                "/api/client-sessions/" + sid + "/commands",
                                json={
                                    "action": "send",
                                    "text": "Follow-up delivered from Arena",
                                },
                            )
                            send.raise_for_status()
                            command, row = wait_command(send.json()["id"])
                            if command["status"] != "acknowledged":
                                raise RuntimeError(
                                    "Native SDK rejected Send: " + json.dumps(command)
                                )
                            for _ in range(100):
                                row = owner.get("/api/client-sessions/" + sid).json()
                                if (
                                    any(
                                        "Follow-up delivered from Arena" in m["content"]
                                        and m["role"] == "assistant"
                                        for m in row["messages"]
                                    )
                                    and row["status"] == "idle"
                                ):
                                    break
                                time.sleep(0.1)
                            else:
                                raise RuntimeError(
                                    "Follow-up did not produce a native assistant reply"
                                )
                            prompt["parts"][0]["text"] = "SLOW " + "waiting " * 200
                            sdk.post(
                                "/session/" + native_id + "/prompt_async", json=prompt
                            ).raise_for_status()
                            for _ in range(100):
                                row = owner.get("/api/client-sessions/" + sid).json()
                                if row["status"] != "idle":
                                    break
                                time.sleep(0.05)
                            stop = owner.post(
                                "/api/client-sessions/" + sid + "/commands",
                                json={"action": "stop"},
                            )
                            stop.raise_for_status()
                            command, row = wait_command(stop.json()["id"])
                            if command["status"] != "acknowledged":
                                raise RuntimeError("Native SDK rejected Stop")
                            for _ in range(100):
                                status = (
                                    sdk.get("/session/status")
                                    .json()
                                    .get(native_id, {"type": "idle"})
                                )
                                if status["type"] == "idle":
                                    break
                                time.sleep(0.05)
                            else:
                                raise RuntimeError("Native SDK session did not stop")
                            results["native_sdk_send_stop"] = True
                            results["correlated_trace"] = bool(row["arena_traces"])
                            if not results["correlated_trace"]:
                                raise RuntimeError(
                                    "Provider request did not correlate with native session"
                                )
                    finally:
                        native.terminate()
                        try:
                            native.wait(timeout=8)
                        except subprocess.TimeoutExpired:
                            native.kill()
                            native.wait(timeout=3)
                    results["requests"] = len(engine.requests)
                    (output / "summary.json").write_text(
                        json.dumps(results, indent=2) + "\n"
                    )
                    print(json.dumps(results))
            finally:
                arena.stop()
                (output / "arena.log").write_text(
                    arena.log_path.read_text().replace(
                        locals().get("key", "missing-key"), "[REDACTED]"
                    )
                )
                for path in (temp / "share").rglob("*.log"):
                    (output / ("opencode-" + path.name)).write_text(
                        path.read_text(errors="replace").replace(
                            locals().get("key", "missing-key"), "[REDACTED]"
                        )
                    )
    finally:
        engine.shutdown()
        engine.server_close()
        worker.join(timeout=3)


if __name__ == "__main__":
    main()
