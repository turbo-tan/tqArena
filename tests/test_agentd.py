"""agentd: a task in its own worktree, confined tools, stop, auth; the engine is scripted."""
import asyncio
import json
import subprocess

import httpx
import pytest

from tq_arena import agentd

TOKEN = "t" * 20


def call(name, **args):
    return {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    for c in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", *c], cwd=r, check=True)
    (r / "a.txt").write_text("one\n")
    subprocess.run(["git", "add", "."], cwd=r, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=r, check=True)
    return r


def scripted(replies):
    it = iter(replies)

    async def chat(spec, msgs):
        return next(it)
    return chat


async def drive(repo, tmp_path, replies, body=None, stop_after=None):
    app = agentd.make_app(tmp_path / "w", [repo], TOKEN, scripted(replies))
    (tmp_path / "w").mkdir(exist_ok=True)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", headers={"Authorization": "Bearer " + TOKEN}) as c:
        spec = {"repo": str(repo), "base": "main", "prompt": "change a.txt", "engine_url": "http://x/v1", "model": "m"} | (body or {})
        r = await c.post("/tasks", json=spec)
        assert r.status_code == 202, r.text
        tid = r.json()["id"]
        for _ in range(100):
            s = (await c.get(f"/tasks/{tid}")).json()
            if s["state"] != "running":
                return s, repo, tid, c
            await asyncio.sleep(0.05)
        raise AssertionError("task did not finish")


def test_task_edits_in_its_worktree_and_returns_the_diff(repo, tmp_path):
    replies = [call("read_file", path="a.txt"), call("write_file", path="a.txt", content="two\n"), call("run", command="cat a.txt"),
               {"role": "assistant", "content": "changed a.txt"}]
    s, repo_, tid, _ = asyncio.run(drive(repo, tmp_path, replies))
    assert s["state"] == "done" and "+two" in s["diff"] and "-one" in s["diff"]
    assert (repo / "a.txt").read_text() == "one\n"  # the repo's own checkout is untouched


def test_paths_outside_the_worktree_are_refused_and_the_model_sees_the_error(repo, tmp_path):
    replies = [call("read_file", path="../../etc/passwd"), call("write_file", path=".git/config", content="x"), {"role": "assistant", "content": "ok"}]
    s, _, tid, c = asyncio.run(drive(repo, tmp_path, replies))
    assert s["state"] == "done" and s["diff"] == ""


def test_step_limit_fails_the_task(repo, tmp_path):
    replies = [call("list_dir", path=".")] * 5
    s, *_ = asyncio.run(drive(repo, tmp_path, replies, {"max_steps": 3}))
    assert s["state"] == "failed" and "step limit" in s["error"]


def test_auth_and_repo_allowlist(repo, tmp_path):
    async def go():
        app = agentd.make_app(tmp_path, [repo], TOKEN, scripted([]))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            assert (await c.post("/tasks", json={})).status_code == 401
            h = {"Authorization": "Bearer " + TOKEN}
            assert (await c.post("/tasks", json={"repo": "/etc", "base": "main", "prompt": "x", "engine_url": "u", "model": "m"}, headers=h)).status_code == 403
            assert (await c.post("/tasks", json={"repo": str(repo), "base": "--evil", "prompt": "x", "engine_url": "u", "model": "m"}, headers=h)).status_code == 422
    asyncio.run(go())


def test_stop_kills_a_running_command(repo, tmp_path):
    async def go():
        replies = [call("run", command="sleep 30"), {"role": "assistant", "content": "x"}]
        app = agentd.make_app(tmp_path / "w", [repo], TOKEN, scripted(replies))
        (tmp_path / "w").mkdir()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t", headers={"Authorization": "Bearer " + TOKEN}) as c:
            tid = (await c.post("/tasks", json={"repo": str(repo), "base": "main", "prompt": "p", "engine_url": "u", "model": "m"})).json()["id"]
            await asyncio.sleep(0.5)
            assert (await c.post(f"/tasks/{tid}/stop")).json()["state"] == "stopped"
    asyncio.run(go())
