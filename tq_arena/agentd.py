"""agentd: runs one coding task on this machine, in its own git worktree, driven by any OpenAI-compatible engine (tqserve).

  POST /tasks            {repo, base, prompt, engine_url, model, max_steps?, max_seconds?}  -> {id}
  GET  /tasks/{id}       state, steps so far, final diff when done
  GET  /tasks/{id}/events   server-sent events (one JSON object per step)
  POST /tasks/{id}/stop  kill the task and its process group

The task works in <root>/<id> (a worktree of `repo` on branch crew/<id>); the agent has four tools (list_dir, read_file,
write_file, run) confined to that folder, and never touches the repo's own checkout or branches. Needs TQ_AGENTD_TOKEN
(Bearer) and TQ_AGENTD_REPOS (colon-separated repo paths a task may use). Binds 127.0.0.1 by default; reach it over SSH or
Tailscale. Run: python -m tq_arena.agentd --port 8790
"""
import asyncio
import json
import os
import re
import secrets
import signal
import subprocess
import time
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse

MAX_OUT = 12000
SYSTEM = ("You are a coding agent working in a git worktree. Use the tools to inspect files, edit them and run tests. "
          "Change only what the task needs. When the task is done and checked, reply with a short summary and no tool call.")
TOOLS = [
    {"type": "function", "function": {"name": n, "description": d, "parameters": {"type": "object", "properties": p, "required": list(p)}}}
    for n, d, p in (
        ("list_dir", "List a folder (relative path, '.' for the root).", {"path": {"type": "string"}}),
        ("read_file", "Read a text file.", {"path": {"type": "string"}}),
        ("write_file", "Write a whole text file (creates folders).", {"path": {"type": "string"}, "content": {"type": "string"}}),
        ("run", "Run a shell command in the worktree root (60 s limit).", {"command": {"type": "string"}}),
    )
]


class Task:
    def __init__(self, tid, spec, work):
        self.id, self.spec, self.work = tid, spec, work
        self.state, self.steps, self.diff, self.error = "running", [], "", None
        self.proc = None
        self.task = None
        self.subs = []

    def emit(self, ev):
        ev["t"] = round(time.time(), 2)
        self.steps.append(ev)
        for q in self.subs:
            q.put_nowait(ev)


def confine(work, rel):
    p = (work / rel).resolve()
    if p != work and work not in p.parents:
        raise ValueError("path outside the task folder")
    return p


def tool(task, name, args):
    work = task.work
    if name == "list_dir":
        p = confine(work, args["path"])
        return "\n".join(sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir() if x.name != ".git"))[:MAX_OUT]
    if name == "read_file":
        return confine(work, args["path"]).read_text(errors="replace")[:MAX_OUT]
    if name == "write_file":
        p = confine(work, args["path"])
        if ".git" in p.relative_to(work).parts:
            raise ValueError("cannot write inside .git")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(args["content"])
        return f"wrote {len(args['content'])} characters to {args['path']}"
    if name == "run":
        env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD", k)}
        task.proc = subprocess.Popen(args["command"], shell=True, cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, start_new_session=True)
        try:
            out, _ = task.proc.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            os.killpg(task.proc.pid, signal.SIGKILL)
            out, _ = task.proc.communicate()
            out = (out or "") + "\n[killed after 60 s]"
        return f"exit {task.proc.returncode}\n{(out or '')[-MAX_OUT:]}"
    raise ValueError("unknown tool " + name)


async def loop(task, chat):
    spec = task.spec
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": spec["prompt"]}]
    deadline = time.time() + spec.get("max_seconds", 900)
    for step in range(spec.get("max_steps", 30)):
        if time.time() > deadline:
            raise TimeoutError("task time limit")
        reply = await chat(spec, msgs)
        msgs.append(reply)
        calls = reply.get("tool_calls") or []
        if not calls:
            task.emit({"type": "final", "text": reply.get("content") or ""})
            return
        for c in calls:
            fn = c["function"]
            try:
                out = await asyncio.to_thread(tool, task, fn["name"], json.loads(fn.get("arguments") or "{}"))
            except Exception as exc:  # noqa: BLE001 (the model sees the error and can fix its call)
                out = "error: " + str(exc)
            task.emit({"type": "tool", "name": fn["name"], "args": fn.get("arguments", "")[:400], "out": out[:600]})
            msgs.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": out})
    raise RuntimeError("step limit reached")


async def http_chat(spec, msgs):
    async with httpx.AsyncClient(timeout=600) as c:
        r = await c.post(spec["engine_url"].rstrip("/") + "/chat/completions",
                         json={"model": spec["model"], "messages": msgs, "tools": TOOLS, "temperature": 0, "max_tokens": 4096})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]


def git(*a, cwd):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True).stdout


def make_app(root, repos, token, chat=http_chat):
    app = FastAPI()
    tasks = {}
    root = Path(root).resolve()
    repos = {Path(r).resolve() for r in repos}

    @app.middleware("http")
    async def auth(request: Request, call_next):
        if not secrets.compare_digest(request.headers.get("authorization", ""), "Bearer " + token):
            from fastapi.responses import JSONResponse
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)

    async def run(task):
        try:
            await asyncio.wait_for(loop(task, chat), timeout=task.spec.get("max_seconds", 900) + 30)
            task.state = "done"
        except asyncio.CancelledError:
            task.state = "stopped"
        except Exception as exc:  # noqa: BLE001
            task.state, task.error = "failed", str(exc)
        finally:
            if task.proc and task.proc.poll() is None:
                os.killpg(task.proc.pid, signal.SIGKILL)
            try:
                git("add", "-A", "--", ".", ":(exclude,glob)**/__pycache__/**", ":(exclude,glob)**/*.pyc", ":(exclude,glob)**/node_modules/**", cwd=task.work)
                task.diff = git("diff", "--cached", task.spec["base"], cwd=task.work)[:200000]
            except subprocess.CalledProcessError as exc:
                task.error = (task.error or "") + " diff failed: " + str(exc.stderr)[:200]
            task.emit({"type": "end", "state": task.state})

    @app.post("/tasks", status_code=202)
    async def create(req: Request):
        spec = await req.json()
        repo = Path(str(spec.get("repo", ""))).resolve()
        if repo not in repos:
            raise HTTPException(403, "repo is not allowed on this machine")
        for k in ("base", "prompt", "engine_url", "model"):
            if not isinstance(spec.get(k), str) or not spec[k]:
                raise HTTPException(422, f"{k} is required")
        if not re.fullmatch(r"[\w./-]{1,100}", spec["base"]) or spec["base"].startswith("-"):
            raise HTTPException(422, "invalid base")
        tid = uuid.uuid4().hex[:10]
        work = root / tid
        try:
            git("worktree", "add", "-b", "crew/" + tid, str(work), spec["base"], cwd=repo)
        except subprocess.CalledProcessError as exc:
            raise HTTPException(422, "worktree failed: " + exc.stderr[:200]) from exc
        t = tasks[tid] = Task(tid, spec, work.resolve())
        t.task = asyncio.create_task(run(t))
        return {"id": tid, "branch": "crew/" + tid, "path": str(work)}

    def get(tid):
        if tid not in tasks:
            raise HTTPException(404, "unknown task")
        return tasks[tid]

    @app.get("/tasks/{tid}")
    async def status(tid: str):
        t = get(tid)
        return {"id": t.id, "state": t.state, "error": t.error, "steps": len(t.steps), "last": t.steps[-1] if t.steps else None, "diff": t.diff}

    @app.post("/tasks/{tid}/stop")
    async def stop(tid: str):
        t = get(tid)
        if t.proc and t.proc.poll() is None:
            os.killpg(t.proc.pid, signal.SIGKILL)
        t.task.cancel()
        await asyncio.gather(t.task, return_exceptions=True)
        return {"state": t.state}

    @app.get("/tasks/{tid}/events")
    async def events(tid: str):
        t = get(tid)
        q = asyncio.Queue()
        for ev in t.steps:
            q.put_nowait(ev)
        t.subs.append(q)

        async def gen():
            try:
                while True:
                    ev = await q.get()
                    yield "data: " + json.dumps(ev) + "\n\n"
                    if ev["type"] == "end":
                        return
            finally:
                t.subs.remove(q)
        return StreamingResponse(gen(), media_type="text/event-stream")

    return app


def main():
    import argparse

    import uvicorn
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--root", default=os.path.expanduser("~/work/agentd"))
    a = ap.parse_args()
    token, repos = os.environ.get("TQ_AGENTD_TOKEN", ""), [r for r in os.environ.get("TQ_AGENTD_REPOS", "").split(":") if r]
    if len(token) < 16 or not repos:
        raise SystemExit("set TQ_AGENTD_TOKEN (16+ characters) and TQ_AGENTD_REPOS (colon-separated repo paths)")
    Path(a.root).mkdir(parents=True, exist_ok=True)
    uvicorn.run(make_app(a.root, repos, token), host=a.host, port=a.port)


if __name__ == "__main__":
    main()
