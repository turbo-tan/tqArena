"""Session history of the coding apps: found by folder, readable, and copied into a chat without rights to change anything."""
import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tq_arena import agent_sessions, chat_settings
from tq_arena.store import DuckDBStore


def lines(path, *records):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records))


def table(path, sql, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute(sql)
    for row in rows:
        db.execute(f"INSERT INTO {sql.split()[2]} VALUES ({','.join('?' * len(row))})", row)
    db.commit()
    db.close()


@pytest.fixture
def apps(tmp_path, monkeypatch):
    """A home folder with one session of each app in the project, and one of another project."""
    home, project = tmp_path / "home", tmp_path / "home" / "project"
    (project / "sub").mkdir(parents=True)
    (home / "project-two").mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("TQ_ARENA_WORKSPACES", raising=False)
    say = lambda role, content, folder=project, **more: {"type": role, "cwd": str(folder), "message": {"role": role, "content": content}, **more}
    lines(home / ".claude/projects/a/claude-1.jsonl", say("user", "<system-reminder>secret rule</system-reminder>Fix the login page"),
          say("assistant", [{"type": "thinking", "thinking": "hidden thought"}, {"type": "text", "text": "I will look."}]),
          say("user", [{"type": "tool_result", "content": "tool output"}]), say("assistant", [{"type": "text", "text": "Fixed."}]),
          say("user", "from a helper", isSidechain=True), {"type": "custom-title", "customTitle": "Login page"})
    lines(home / ".claude/projects/b/claude-2.jsonl", say("user", "Another project", home / "project-two"))
    lines(home / ".claude/projects/a/claude-3.jsonl", say("user", "Run by a script", entrypoint="sdk-cli"))
    rollout = home / ".codex/sessions/2026/codex-1.jsonl"
    lines(rollout, *({"type": "response_item", "payload": {"type": "message", "role": role, "content": [{"type": kind, "text": text}]}} for role, kind, text in (
        ("developer", "input_text", "rules"), ("user", "input_text", "<environment_context>x</environment_context>"), ("user", "input_text", "Write the tests"),
        ("assistant", "output_text", "Tests are written."))))
    columns = "id, rollout_path, cwd, title, first_user_message, updated_at, archived, source"
    table(home / ".codex/state_5.sqlite", f"CREATE TABLE threads ({columns})", ("codex-1", str(rollout), str(project / "sub"), "Write the tests", "", 1_790_000_000, 0, "cli"),
          ("codex-2", str(rollout), str(project), "Archived", "", 1, 1, "cli"), ("codex-3", str(tmp_path / "elsewhere.jsonl"), str(project), "Wrong place", "", 2, 0, "cli"),
          ("codex-4", str(rollout), str(project), "Run by a script", "", 3, 0, "exec"))
    lines(home / ".gemini/antigravity-cli/brain/agy-1/.system_generated/logs/transcript.jsonl",
          {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "<USER_REQUEST>\nDraw the icon\n</USER_REQUEST>\n<ADDITIONAL_METADATA>time</ADDITIONAL_METADATA>"},
          {"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Here it is."}, {"type": "GENERIC", "source": "MODEL", "content": "tool output"})
    table(home / ".gemini/antigravity-cli/conversation_summaries.db",
          "CREATE TABLE conversation_summaries (conversation_id, title, preview, last_modified_time, workspace_uris, parent_conversation_id)",
          ("agy-1", "", "", "2026-12-24 10:15:06.59438784+00:00", json.dumps([project.as_uri()]), None))
    store = home / ".local/share/opencode/opencode.db"
    table(store, "CREATE TABLE session (id, directory, title, time_updated, parent_id)", ("open-1", str(project), "Rename a file", 1_790_000_001_000, None), ("open-2", str(project), "Helper", 1, "open-1"))
    table(store, "CREATE TABLE message (id, session_id, time_created, data)", ("m1", "open-1", 1, '{"role":"user"}'), ("m2", "open-1", 2, '{"role":"assistant"}'))
    table(store, "CREATE TABLE part (id, message_id, data)", ("p1", "m1", '{"type":"text","text":"Rename it"}'), ("p2", "m1", '{"type":"text","text":"added by the app","synthetic":true}'),
          ("p3", "m2", '{"type":"text","text":"Renamed."}'), ("p4", "m2", '{"type":"tool","text":"tool output"}'))
    return SimpleNamespace(home=home, project=project)


@pytest.fixture
def client(apps, tmp_path):
    store, app, member = DuckDBStore(tmp_path / "chats.db"), FastAPI(), []
    agent_sessions.install(SimpleNamespace(app=app, vault=SimpleNamespace(configured=True), get_store=lambda: store, load_config=lambda: {}, team_manager=SimpleNamespace(current_user=lambda: member and member[0])))
    with TestClient(app) as c:
        yield SimpleNamespace(http=c, store=store, member=member, folder=str(apps.project))
    store.close()


def listed(client, folder=None):
    reply = client.http.get("/api/agent-sessions", params={"folder": folder or client.folder})
    assert reply.status_code == 200, reply.text
    return {s["id"]: s for s in reply.json()["sessions"]}


def test_only_the_sessions_of_this_folder_with_their_titles(client, apps):
    found = listed(client)
    assert {k: v["title"] for k, v in found.items()} == {"claude-1": "Login page", "codex-1": "Write the tests", "codex-3": "Wrong place", "agy-1": "Draw the icon", "open-1": "Rename a file"}
    assert list(listed(client, str(apps.home / "project-two"))) == ["claude-2"]  # its name begins like the other folder
    assert found["codex-1"]["command"] == f"cd {apps.project}/sub && codex resume codex-1"


@pytest.mark.parametrize("app,sid,said", [
    ("claude", "claude-1", ["Fix the login page", "I will look.\n\nFixed."]), ("codex", "codex-1", ["Write the tests", "Tests are written."]),
    ("antigravity", "agy-1", ["Draw the icon", "Here it is."]), ("opencode", "open-1", ["Rename it", "Renamed."])])
def test_what_was_said_without_thoughts_tools_and_app_text(client, app, sid, said):
    reply = client.http.get(f"/api/agent-sessions/{app}/{sid}", params={"folder": client.folder})
    assert [m["content"] for m in reply.json()["messages"]] == said


def test_the_apps_files_stay_as_they_are(client, apps):
    state = lambda: {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in apps.home.rglob("*") if p.is_file()}
    before = state()
    for sid, session in listed(client).items():
        client.http.get(f"/api/agent-sessions/{session['app']}/{sid}", params={"folder": client.folder})
    client.http.post("/api/agent-sessions/claude/claude-1/continue", params={"folder": client.folder})
    assert state() == before


def test_continue_makes_a_chat_that_can_only_read(client):
    reply = client.http.post("/api/agent-sessions/claude/claude-1/continue", params={"folder": client.folder, "engine": "local", "model": "m"})
    chat = client.store.session(reply.json()["id"])
    assert chat["title"] == "Login page" and [m["content"] for m in chat["panes"][0]["history"]] == ["Fix the login page", "I will look.\n\nFixed."]
    assert (chat["panes"][0]["engine"], chat["panes"][0]["model"]) == ("local", "m")
    assert chat_settings.read(client.store, reply.json()["id"]) == {"tools": {}, "workdir": client.folder, "workspace_mode": "readonly"}


def test_members_other_folders_and_files_elsewhere_are_refused(client, tmp_path):
    lines(tmp_path / "elsewhere.jsonl", {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "private"}]}})
    get = lambda path, folder=client.folder: client.http.get("/api/agent-sessions" + path, params={"folder": folder})
    assert get("/codex/codex-3").status_code == 422  # the database of Codex names a file outside its folder
    assert get("/claude/claude-2").status_code == 404  # a session of another folder
    assert get("", "/etc").status_code == 422
    client.member.append({"id": "someone"})
    assert [get("").status_code, get("/claude/claude-1").status_code] == [403, 403]
    assert get("").json()["detail"] == "Session history needs the owner's account"
    assert client.http.post("/api/agent-sessions/claude/claude-1/continue", params={"folder": client.folder}).status_code == 403


def test_a_long_session_keeps_the_first_request_and_the_end():
    said = [{"role": "user", "content": "The goal"}, *({"role": "assistant", "content": str(i) * 9000} for i in range(9))]
    kept = agent_sessions.handover(said)
    assert kept[0]["content"].startswith("The goal\n\n[3 later messages") and [m["content"][0] for m in kept[1:]] == list("345678")
    assert said[0]["content"] == "The goal" and agent_sessions.handover(said[:3]) == said[:3]


def test_a_broken_file_does_not_hide_the_other_apps(client, apps):
    (apps.home / ".codex/state_5.sqlite").write_bytes(b"not a database, but long enough to be looked at" * 40)
    (apps.home / ".claude/projects/a/broken.jsonl").write_bytes(b'{"cut off\n\xff\xfe\n')
    reply = client.http.get("/api/agent-sessions", params={"folder": client.folder}).json()
    assert reply["failed"] == ["Codex"] and {s["app"] for s in reply["sessions"]} == {"claude", "antigravity", "opencode"}
