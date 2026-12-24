"""The CLI shares Arena discovery and leaves a saved connection intact."""

import os
import re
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


def guided(monkeypatch, tmp_path, *argv):
    """What `tqarena setup --guided` opens in the browser, and the ports it would start on."""
    from types import SimpleNamespace

    import uvicorn
    from tq_arena import discovery

    opened, started = [], []
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(discovery, "open_browser", opened.append)
    monkeypatch.setattr(uvicorn, "run", lambda *a, port, **k: started.append(port))
    app = SimpleNamespace(state=SimpleNamespace())
    discovery.cli(SimpleNamespace(DATA=tmp_path, app=app, startup_problem=lambda: None), ["--guided", *argv])
    return opened, started


def test_guided_setup_opens_the_tqarena_that_runs_with_https(monkeypatch, tmp_path):
    import socket

    from tq_arena.startup import remember

    with socket.create_server(("127.0.0.1", 0)) as running:
        port = running.getsockname()[1]
        remember(tmp_path, "127.0.0.1", port, tls=True)
        assert guided(monkeypatch, tmp_path) == ([f"https://127.0.0.1:{port}/?setup=1"], [])
        assert guided(monkeypatch, tmp_path, "--port", str(port)) == ([f"https://127.0.0.1:{port}/?setup=1"], [])


def test_guided_setup_takes_the_next_port_when_another_program_has_7860(monkeypatch, tmp_path, capsys):
    import pytest
    from tq_arena import discovery

    monkeypatch.setattr(discovery, "responding", lambda port: False)
    monkeypatch.setattr(discovery, "port_free", lambda port: port > 7861)
    assert guided(monkeypatch, tmp_path)[1] == [7862]
    assert "http://127.0.0.1:7862/?setup=1" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="7861 is already in use"):  # a port that was asked for is not replaced
        guided(monkeypatch, tmp_path, "--port", "7861")


def test_the_first_page_of_the_download_names_the_port_of_the_readme():
    root = Path(__file__).parents[1]
    text = (root / "OPEN-ME.txt").read_text()
    assert "localhost:7860" in text and "7862" not in text and "localhost:7860" in (root / "README.md").read_text()


def test_the_notice_names_every_library_that_comes_with_it():
    root = Path(__file__).parents[1]
    notice = (root / "NOTICE").read_text()
    vendor = root / "static/vendor"
    for file in vendor.iterdir():
        assert f"static/vendor/{file.name}" in notice, file.name
    for head in ("purify.min.js", "highlight.min.js", "marked.min.js"):
        version = re.search(r"v?(\d+\.\d+\.\d+)", (vendor / head).read_text()[:200])[1]
        assert version in notice, head
