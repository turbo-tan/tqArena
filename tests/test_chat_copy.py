"""A working copy for one chat with real git repositories: make, bring back, conflicts, remove."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_changes import new_repository, sh
from tq_arena import agent_tools, chat_copy
from tq_arena.changes import Refused


@pytest.fixture
def repo(tmp_path, monkeypatch):
    return new_repository(tmp_path / "home" / "project", monkeypatch)


@pytest.fixture
def copy(repo):
    return repo / chat_copy.make(repo, "Fix the Login!")["folder"]


def commit(folder, name, text):
    (folder / name).write_text(text)
    sh(folder, "git", "add", name)
    sh(folder, "git", "commit", "-qm", "work on " + name)


def test_a_copy_has_its_own_branch_and_the_project_does_not_change(repo, copy):
    before = sh(repo, "git", "status", "--porcelain")
    assert copy == repo / ".tqarena/copies/fix-the-login"
    assert sh(copy, "git", "branch", "--show-current") == "chat/fix-the-login"
    assert (copy / "a.txt").read_text() == "one\ntwo\n" and not (copy / "new file.txt").exists()  # from the last commit
    (copy / "a.txt").write_text("changed in the copy\n")
    assert (repo / "a.txt").read_text() == "one\n2\n"
    assert sh(repo, "git", "status", "--porcelain") == before and ".tqarena" not in before
    shown = chat_copy.state(repo)
    assert shown["copy"] is None and [(c["name"], c["unsaved"], c["commits"]) for c in shown["others"]] == [("fix-the-login", 1, 0)]
    assert shown["source_unsaved"] == 4
    again = chat_copy.make(repo, "fix the login")
    assert again["branch"] == "chat/fix-the-login-2"
    with pytest.raises(Refused, match="already"):
        chat_copy.make(copy, "x")


def test_the_tools_of_the_project_folder_do_not_look_into_copies(repo, copy):
    (copy / "only-here.txt").write_text("needle\n")
    run = agent_tools._run_ws_sync
    assert ".tqarena" not in run("ws_list_dir", {}, repo, "readonly")
    assert run("ws_grep", {"pattern": "needle"}, repo, "readonly") == "(no matches)"
    assert "needle" in run("ws_grep", {"pattern": "needle"}, copy, "readonly")


def test_a_folder_inside_the_repository_stays_that_folder(repo):
    made = chat_copy.make(repo / "sub", "")
    assert made["folder"] == str(repo / ".tqarena/copies/chat/sub")
    assert chat_copy.state(repo / ".tqarena/copies/chat/sub")["source"] == str(repo / "sub")


def test_bring_back_and_remove(repo, copy):
    (copy / "made.txt").write_text("new\n")
    for action in (chat_copy.bring_back, lambda c: chat_copy.remove(c, [])):
        with pytest.raises(Refused, match="not committed"):
            action(copy)
    commit(copy, "made.txt", "new\n")
    assert chat_copy.bring_back(copy) == {"commits": 1, "branch": "main"}
    assert (repo / "made.txt").read_text() == "new\n"
    assert (repo / "a.txt").read_text() == "one\n2\n" and (repo / "new file.txt").exists()  # open work of the user is still there
    with pytest.raises(Refused, match="no new commit"):
        chat_copy.bring_back(copy)
    with pytest.raises(Refused, match="still works"):
        chat_copy.remove(copy, [copy / "sub"])
    assert chat_copy.remove(copy, [repo]) == {"source": str(repo), "kept_branch": ""}
    assert not (repo / ".tqarena").exists() and sh(repo, "git", "branch", "--list", "chat/*") == ""
    assert "tqarena-copy" not in (repo / ".git/config").read_text()


def test_a_branch_that_is_not_merged_stays(repo, copy):
    commit(copy, "made.txt", "new\n")
    assert chat_copy.remove(copy, [])["kept_branch"] == "chat/fix-the-login"
    assert sh(repo, "git", "show", "chat/fix-the-login:made.txt") == "new"


def test_commits_on_no_branch_are_not_lost(repo, copy):
    sh(copy, "git", "switch", "-q", "--detach")
    commit(copy, "made.txt", "new\n")
    with pytest.raises(Refused, match="on no branch"):
        chat_copy.remove(copy, [])


def test_a_conflict_changes_nothing(repo, copy):
    commit(copy, "same.txt", "from the copy\n")
    commit(repo, "same.txt", "from the project\n")
    before = sh(repo, "git", "rev-parse", "HEAD"), sh(repo, "git", "status", "--porcelain")
    with pytest.raises(Refused, match="same.txt"):
        chat_copy.bring_back(copy)
    assert (sh(repo, "git", "rev-parse", "HEAD"), sh(repo, "git", "status", "--porcelain")) == before
    assert (repo / "same.txt").read_text() == "from the project\n"


def test_open_work_on_the_same_file_is_never_overwritten(repo, copy):
    commit(copy, "a.txt", "from the copy\n")
    with pytest.raises(Refused, match="a.txt"):
        chat_copy.bring_back(copy)
    assert (repo / "a.txt").read_text() == "one\n2\n"


def test_files_that_git_leaves_out_are_named(repo, copy):
    commit(copy, ".gitignore", "build/\n")
    (copy / "build").mkdir()
    (copy / "build/out").write_text("x")
    shown = chat_copy.state(copy)["copy"]
    assert (shown["ignored"], shown["ignored_count"], shown["unsaved"]) == (["build/"], 1, 0)


def test_a_folder_that_tqarena_did_not_make_is_not_touched(repo):
    sh(repo, "git", "worktree", "add", "-q", "-b", "mine", str(repo.parent / "mine"))
    for action in (chat_copy.bring_back, lambda c: chat_copy.remove(c, [])):
        with pytest.raises(Refused, match="not a copy"):
            action(repo.parent / "mine")


def test_only_the_owner_and_only_when_no_chat_uses_it(repo):
    chats, member = [], [None]
    app = FastAPI()
    chat_copy.install(SimpleNamespace(app=app, vault=SimpleNamespace(configured=True), team_manager=SimpleNamespace(current_user=lambda: member[0]),
                                      get_store=lambda: SimpleNamespace(control_list=lambda *a: chats)))
    client = TestClient(app)
    made = client.post("/api/copies", json={"folder": str(repo), "name": "One"}).json()
    chats.append({"id": "c", "workdir": made["folder"], "workspace_mode": "edit"})
    assert client.post("/api/copies/remove", json={"folder": made["folder"]}).status_code == 422
    assert client.get("/api/copies", params={"folder": "/etc"}).status_code == 422
    member[0] = "someone"
    assert client.get("/api/copies", params={"folder": str(repo)}).status_code == 403
    member[0] = None
    chats[0]["workspace_mode"] = "off"
    assert client.post("/api/copies/remove", json={"folder": made["folder"]}).status_code == 200
