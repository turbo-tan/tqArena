"""Confined local workspace tools and Chat workspace picker tests."""
import os
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json

import pytest
from playwright.sync_api import expect

from test_modes_e2e import fresh, show_full_controls
from tq_arena import agent_tools


def run_async(coro):
    with ThreadPoolExecutor(1) as ex:
        return ex.submit(asyncio.run, coro).result()


def test_workspace_tools_confine_paths_and_enforce_mode(tmp_path, monkeypatch):
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / ".git").mkdir()
    (ws / "app.py").write_text("line1\nneedle_here\nline3\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")

    monkeypatch.setenv("TQ_ARENA_WORKSPACES", str(tmp_path))
    wd = agent_tools.resolve_workspace_dir(str(ws))

    listed = run_async(agent_tools.run_workspace_tool("ws_list_dir", {"path": "."}, wd, "readonly"))
    assert "app.py" in listed and ".git" not in listed

    snippet = run_async(agent_tools.run_workspace_tool("ws_read_file", {"path": "app.py", "start_line": 2, "end_line": 2}, wd, "readonly"))
    assert "2: needle_here" in snippet

    hits = run_async(agent_tools.run_workspace_tool("ws_grep", {"pattern": "needle_here", "path": "."}, wd, "readonly"))
    assert "needle_here" in hits

    with pytest.raises(ValueError, match="outside the active workspace"):
        run_async(agent_tools.run_workspace_tool("ws_read_file", {"path": "../outside.txt"}, wd, "readonly"))

    with pytest.raises(ValueError, match="read-only"):
        run_async(agent_tools.run_workspace_tool("ws_write_file", {"path": "new.txt", "content": "x"}, wd, "readonly"))

    with pytest.raises(ValueError, match="read-only"):
        run_async(agent_tools.run_workspace_tool("ws_run", {"command": "pwd"}, wd, "readonly"))

    wrote = run_async(agent_tools.run_workspace_tool("ws_write_file", {"path": "sub/new.txt", "content": "hello"}, wd, "edit"))
    assert "wrote 5 characters" in wrote
    assert (ws / "sub" / "new.txt").read_text(encoding="utf-8") == "hello"

    with pytest.raises(ValueError, match=".git"):
        run_async(agent_tools.run_workspace_tool("ws_write_file", {"path": ".git/HEAD", "content": "bad"}, wd, "edit"))

    ran = run_async(agent_tools.run_workspace_tool("ws_run", {"command": "pwd && cat sub/new.txt"}, wd, "edit"))
    assert str(ws) in ran and "hello" in ran


def test_suggested_folder_is_one_that_can_be_used(arena, tmp_path, monkeypatch):
    """With TQ_ARENA_WORKSPACES the folder dialog opened with tqArena's own folder, which the server then refused."""
    assert arena.get("/api/workspaces").json()["default"] == str(arena.root)
    monkeypatch.setenv("TQ_ARENA_WORKSPACES", str(tmp_path))
    arena.restart()
    assert arena.get("/api/workspaces").json()["default"] == str(tmp_path)


def test_every_project_is_offered_and_the_last_used_first(tmp_path, monkeypatch):
    """The list ended after ten folders in the order of the alphabet, so most projects were missing."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TQ_ARENA_WORKSPACES", raising=False)
    for number in range(30):
        index = tmp_path / f"code/project-{number:02}/.git/index"
        index.parent.mkdir(parents=True)
        index.touch()
        os.utime(index, (1000 + number, 1000 + number))
    copy = tmp_path / "code/copy"
    copy.mkdir()
    (copy / ".git").write_text(f"gitdir: {tmp_path}/code/project-03/.git\n")
    (tmp_path / "code/no-project").mkdir()
    names = [f["label"] for f in agent_tools.list_workspace_roots() if f["path"].startswith(str(tmp_path / "code"))]
    assert names == [f"project-{n:02}" for n in range(29, 3, -1)] + ["copy", "project-03", "project-02", "project-01", "project-00"]


def test_workspaces_api_and_chat_tool_validation(arena, tmp_path, monkeypatch):
    ws = tmp_path / "proj"
    ws.mkdir()
    (ws / "readme.md").write_text("# Sample\n", encoding="utf-8")
    monkeypatch.setenv("TQ_ARENA_WORKSPACES", str(tmp_path))

    r = arena.get("/api/workspaces")
    assert r.status_code == 200
    assert r.json()["ok"] is True

    # Remote/cloud engine rejected for local workspace tools
    cfg = arena.get("/api/config").json()
    arena.put("/api/config", {
        "engines": cfg["engines"] + [{"id": "remote-test", "name": "Remote", "kind": "openai", "base_url": "https://api.example.com/v1", "model": "gpt-4"}],
        "mcp_servers": cfg["mcp_servers"],
        "web_search": cfg["web_search"],
    })
    bad = arena.post("/api/chat", {
        "engine_id": "remote-test",
        "messages": [{"role": "user", "content": "List files"}],
        "workdir": str(ws),
        "workspace_mode": "readonly",
    })
    assert bad.status_code == 422

    # Missing workdir rejected
    mock_eid = cfg["engines"][0]["id"]
    missing = arena.post("/api/chat", {
        "engine_id": mock_eid,
        "messages": [{"role": "user", "content": "List files"}],
        "workdir": str(tmp_path / "nope"),
        "workspace_mode": "readonly",
    })
    assert missing.status_code == 422

    # Verify readonly mode offers only ws_list_dir / ws_read_file / ws_grep and records workspace in system prompt
    r_chat = arena.post("/api/chat", {
        "engine_id": mock_eid,
        "messages": [{"role": "user", "content": "Inspect files"}],
        "workdir": str(ws),
        "workspace_mode": "readonly",
    })
    assert r_chat.status_code == 200
    events = [json.loads(line[5:].strip()) for line in r_chat.text.splitlines() if line.startswith("data:") and line[5:].strip() != "[DONE]"]
    assert any(e.get("type") == "done" for e in events)
    ro_body = arena.engine.requests[-1]["body"]
    assert {t["function"]["name"] for t in ro_body.get("tools", [])} == {"ws_list_dir", "ws_read_file", "ws_grep"}
    assert str(ws.resolve()) in ro_body["messages"][0]["content"]

    # Verify edit mode offers ws_write_file + ws_run as well, and TOOL executes a ws_* tool_call
    r_tool = arena.post("/api/chat", {
        "engine_id": mock_eid,
        "messages": [{"role": "user", "content": "TOOL inspect workspace"}],
        "workdir": str(ws),
        "workspace_mode": "edit",
    })
    assert r_tool.status_code == 200
    tool_events = [json.loads(line[5:].strip()) for line in r_tool.text.splitlines() if line.startswith("data:") and line[5:].strip() != "[DONE]"]
    assert any(e.get("type") == "tool_call" and e.get("name", "").startswith("ws_") for e in tool_events), tool_events
    assert any(e.get("type") == "tool_result" and e.get("name", "").startswith("ws_") for e in tool_events), tool_events
    edit_body = arena.engine.requests[-2]["body"]
    assert {t["function"]["name"] for t in edit_body.get("tools", [])} == {"ws_list_dir", "ws_read_file", "ws_grep", "ws_write_file", "ws_run"}


@pytest.mark.e2e
def test_workspace_picker_attaches_folder_and_persists(page, arena, tmp_path, monkeypatch):
    ws = tmp_path / "demo_repo"
    ws.mkdir()
    monkeypatch.setenv("TQ_ARENA_WORKSPACES", str(tmp_path))
    fresh(page)
    show_full_controls(page)

    page.locator("#toolMenuToggle").click()
    page.locator("#toolMenu .attach-workspace").click()
    dlg = page.locator("#workspacePicker")
    expect(dlg).to_be_visible()
    page.locator("#wsPathInput").fill(str(ws))
    page.locator("#wsModeSelect").select_option("readonly")
    page.locator("#wsPickerApply").click()
    expect(dlg).to_be_hidden()

    chip = page.locator("#workspaceChips .attachment")
    expect(chip).to_be_visible()
    expect(chip).to_contain_text("demo_repo")
    expect(chip).to_contain_text("read only")

    page.reload()
    expect(page.locator("#workspaceChips .attachment")).to_contain_text("demo_repo")
