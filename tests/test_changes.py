"""Changes in the project folder with real git repositories: look, undo and put back, commit, pull request."""
import subprocess
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tq_arena import changes


def sh(folder, *command):
    return subprocess.run(command, cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


def new_repository(folder, monkeypatch):
    monkeypatch.setenv("HOME", str(folder.parent))
    monkeypatch.delenv("TQ_ARENA_WORKSPACES", raising=False)
    folder.mkdir(parents=True)
    sh(folder, "git", "init", "-q", "-b", "main")
    sh(folder, "git", "config", "user.name", "Someone")
    sh(folder, "git", "config", "user.email", "someone@example.test")
    (folder / "sub").mkdir()
    for name, text in {"a.txt": "one\ntwo\n", "gone.txt": "old\n", "sub/b.txt": "b\n", "same.txt": "same\n"}.items():
        (folder / name).write_text(text)
    sh(folder, "git", "add", ".")
    sh(folder, "git", "commit", "-qm", "first")
    (folder / "a.txt").write_text("one\n2\n")
    (folder / "gone.txt").unlink()
    (folder / "new file.txt").write_text("fresh\n")
    (folder / "sub/b.txt").write_text("B\n")
    return folder


@pytest.fixture
def repo(tmp_path, monkeypatch):
    return new_repository(tmp_path / "home" / "project", monkeypatch)


@pytest.fixture
def call(repo):
    app, member = FastAPI(), []
    changes.install(SimpleNamespace(app=app, vault=SimpleNamespace(configured=True), team_manager=SimpleNamespace(current_user=lambda: member and member[0])))
    with TestClient(app) as http:
        def send(path="", status=200, /, folder=repo, **body):
            values = {"folder": str(folder), **body}
            reply = http.post("/api/changes" + path, json=values) if path not in ("", "/diff") else http.get("/api/changes" + path, params=values)
            assert reply.status_code == status, reply.text
            return reply.json() if status == 200 else reply.json()["detail"]
        send.member = member
        yield send


def kinds(state):
    return {f["path"]: f["kind"] for f in state["files"]}


ALL = {"a.txt": "changed", "gone.txt": "deleted", "new file.txt": "new", "sub/b.txt": "changed"}


def test_the_list_and_what_is_different(call, repo):
    state = call()
    assert kinds(state) == ALL and state["branch"] == "main" and state["github"] == ""
    assert {f["path"]: f["lines"] for f in state["files"]}["a.txt"] == [1, 1]
    assert "-two\n+2" in call("/diff", path="a.txt")["diff"] and "+fresh" in call("/diff", path="new file.txt")["diff"]
    assert kinds(call(folder=repo / "sub")) == {"sub/b.txt": "changed"}
    assert "no changes" in call("/diff", 422, path="same.txt") and "no changes" in call("/diff", 422, path="../../etc/passwd")


def test_undo_and_put_back_lose_nothing(call, repo):
    sh(repo, "git", "add", "a.txt", "new file.txt")
    (repo / "a.txt").write_text("later\n")
    saved = call("/undo", paths=["a.txt", "gone.txt", "new file.txt"])
    assert kinds(call()) == {"sub/b.txt": "changed"} and (repo / "a.txt").read_text() == "one\ntwo\n"
    assert not (repo / "new file.txt").exists() and (repo / "gone.txt").exists()
    call("/put-back", undo=saved["undo"])
    assert kinds(call()) == ALL and (repo / "a.txt").read_text() == "later\n" and (repo / "new file.txt").read_text() == "fresh\n"
    assert "not saved any more" in call("/put-back", 422, undo=saved["undo"])


def test_put_back_does_not_write_over_newer_work(call, repo):
    saved = call("/undo", paths=["a.txt"])
    (repo / "a.txt").write_text("newer\n")
    assert "changed again" in call("/put-back", 422, undo=saved["undo"]) and (repo / "a.txt").read_text() == "newer\n"


def test_undo_works_before_the_first_commit(call, repo):
    empty = repo.parent / "empty"
    empty.mkdir()
    sh(empty, "git", "init", "-q")
    (empty / "x").write_text("x")
    saved = call("/undo", folder=empty, paths=["x"])
    assert not (empty / "x").exists()
    call("/put-back", folder=empty, undo=saved["undo"])
    assert (empty / "x").read_text() == "x"


def test_commit_takes_only_the_chosen_files(call, repo):
    sh(repo, "git", "add", "sub/b.txt")
    made = call("/commit", paths=["a.txt", "new file.txt", "gone.txt"], message="Second", branch="try/one")
    assert made["branch"] == "try/one" and sh(repo, "git", "show", "-s", "--format=%an %s") == "Someone Second"
    assert set(sh(repo, "git", "show", "--format=", "--name-only").splitlines()) == {"a.txt", "gone.txt", "new file.txt"}
    assert kinds(call()) == {"sub/b.txt": "changed"} and call()["commits"] == 1
    assert kinds(call(against="branch")) == ALL


def test_what_is_refused(call, repo):
    assert "Write what" in call("/commit", 422, paths=["a.txt"], message=" ")
    assert "at least one" in call("/undo", 422, paths=[]) and "meantime" in call("/undo", 422, paths=["same.txt"])
    call("/commit", 422, paths=["a.txt"], message="x", branch="--force")
    assert "not in a git repository" in call("", 422, folder=repo.parent)
    assert "can not be used" in call("", 422, folder="/etc")
    call.member.append({"id": "someone"})
    call("", 403), call("/undo", 403, paths=["a.txt"]), call("/commit", 403, paths=["a.txt"], message="x")
    assert (repo / "a.txt").read_text() == "one\n2\n"


def test_a_conflict_is_shown_and_left_alone(call, repo):
    sh(repo, "git", "checkout", "-q", "-f", "-b", "other")
    (repo / "a.txt").write_text("other\n")
    sh(repo, "git", "commit", "-qam", "other")
    sh(repo, "git", "checkout", "-q", "main")
    (repo / "a.txt").write_text("main\n")
    sh(repo, "git", "commit", "-qam", "main")
    subprocess.run(["git", "merge", "other"], cwd=repo, capture_output=True)
    assert kinds(call())["a.txt"] == "conflict" and "conflict" in call("/undo", 422, paths=["a.txt"])


def test_looking_starts_no_program_of_the_repository(call, repo):
    for key in ("core.fsmonitor", "diff.external"):
        sh(repo, "git", "config", key, f"touch {repo.parent}/started; false")
    (repo / ".gitattributes").write_text("*.txt diff=own\n")
    sh(repo, "git", "config", "diff.own.textconv", f"touch {repo.parent}/started; cat")
    call(), call("/diff", path="a.txt"), call("/diff", path="new file.txt"), call(against="branch")
    assert not (repo.parent / "started").exists()


def test_pull_request_sends_the_branch_and_gives_the_address(call, repo, monkeypatch):
    far = repo.parent / "far.git"
    sh(repo.parent, "git", "init", "-q", "--bare", str(far))
    sh(repo, "git", "remote", "add", "origin", "https://token@github.com/some/thing.git")
    assert call()["remote"] == "https://github.com/some/thing.git" and call()["github"] == "some/thing"
    assert "new branch" in call("/pull-request", 422, title="T")
    call("/commit", paths=["a.txt"], message="Second", branch="mine")
    sh(repo, "git", "config", f"url.{far}.insteadOf", "https://token@github.com/some/thing.git")
    tools = repo.parent / "tools"
    tools.mkdir()
    (tools / "gh").write_text(f'#!/bin/sh\nprintf "%s|" "$@" > {tools}/said\necho https://github.com/some/thing/pull/7\n')
    (tools / "gh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    monkeypatch.setattr(changes, "github", lambda url: "some/thing")
    assert call("/pull-request", title="A title", text="Why")["url"] == "https://github.com/some/thing/pull/7"
    assert "|--repo|some/thing|--base|main|--head|mine|--title|A title|--body|Why|" in (tools / "said").read_text()
    assert sh(far, "git", "log", "-1", "--format=%s", "mine") == "Second"


@pytest.mark.parametrize("url,name", [("git@github.com:a/b.git", "a/b"), ("ssh://git@github.com/a/b", "a/b"), ("https://github.com/a/b.c.git", "a/b.c"),
                                      ("https://github.com.example.test/a/b", ""), ("/srv/a/b", "")])
def test_github_addresses(url, name):
    assert changes.github(url) == name
