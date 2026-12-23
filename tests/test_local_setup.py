"""The CLI shares Arena discovery and leaves a saved connection intact."""

import os
import subprocess
import sys
from pathlib import Path


def test_setup_cli_selects_existing_connection(arena, engine):
    original = arena.get("/api/config").json()["engines"]
    env = {**os.environ, "TQ_ARENA_DATA_DIR": str(arena.data), "TQ_ARENA_TEST_MODE": "1",
           "TQ_ARENA_CODEX_BIN": "/nonexistent/tqarena-codex", "PYTHONPATH": str(arena.root)}
    result = subprocess.run([sys.executable, "-m", "tq_arena.server", "setup", "--no-open"],
                            cwd=Path(arena.root), env=env, input="\n", text=True,
                            capture_output=True, timeout=20, check=True)
    assert "start_model=fixture-model&connection=fixture" in result.stdout
    assert arena.get("/api/config").json()["engines"] == original
    assert not engine.requests


def test_guided_setup_needs_no_terminal_input(arena, engine):
    env = {**os.environ, "TQ_ARENA_DATA_DIR": str(arena.data), "TQ_ARENA_TEST_MODE": "1",
           "PYTHONPATH": str(arena.root)}
    result = subprocess.run([sys.executable, "-m", "tq_arena.server", "setup",
                             "--guided", "--no-open", "--port", "7832"],
                            cwd=arena.root, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, check=True, timeout=20)
    assert "http://127.0.0.1:7832/?setup=1" in result.stdout
    assert not engine.requests


def test_live_tqserve_lease_is_local_and_checked(tmp_path, engine, monkeypatch):
    import asyncio
    import json
    from types import SimpleNamespace
    from tq_arena import discovery

    if os.name != "posix":
        assert list(discovery.live_leases(tmp_path)) == []
        return
    root = tmp_path / ".local/state/tqllm/servers"
    root.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(discovery, "local_candidates", lambda: [])
    server = SimpleNamespace(load_config=lambda: {"engines": []}, _auth=lambda _: {})
    path = root / f"{engine.server_port}.json"
    lease = dict(pid=os.getpid(), port=engine.server_port, host="127.0.0.1",
                 base_url="https://ignored.invalid", model_id="fixture-model",
                 active_context=8192, requested_context=16384)

    def scan(**changes):
        path.write_text(json.dumps(lease | changes))
        path.chmod(0o600)
        return asyncio.run(discovery.discover(server, scan_clients=False))[0]

    assert not scan()
    assert not scan(requested_context=8192, model_id="stale")
    assert not scan(host="192.0.2.1")
    assert not scan(pid=-1)
    assert not scan(port=0)
    found = scan(reduced_context_consented=True)
    assert len(found) == 1 and found[0]["address"] == engine.url
    assert found[0]["active_context"] == 8192
    assert not engine.requests
    path.chmod(0o644)
    assert list(discovery.live_leases(root)) == []
    path.rename(root / "other")
    path.symlink_to(root / "other")
    assert list(discovery.live_leases(root)) == []
