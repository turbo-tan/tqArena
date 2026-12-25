"""What changed in the project folder of a chat: look, undo, commit, and open a pull request.

Everything goes through the user's own git and gh, with their own login; tqArena keeps no copy and no password. Only the
owner can use it, and every write starts with a click of the owner: no model can reach these routes.

Undo never loses work: the files are first saved in the repository under refs/tqarena/undo/<id>, and Put back restores them.
"""
import asyncio
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import agent_tools
from .local_owner import host_routes
from .redact import redact_secrets, scrub_subprocess_env

MAX_FILES = 500
MAX_DIFF = 200_000
UNDO_REF = "refs/tqarena/undo/"
KINDS = {"A": "new", "?": "new", "D": "deleted"}


class Refused(Exception):
    """A reason the user can read."""


def run(folder, *command, env=None, ok=(0,), seconds=30):
    settings = {**scrub_subprocess_env(keep_git_auth=True), "GIT_LITERAL_PATHSPECS": "1", "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", "LC_ALL": "C", **(env or {})}
    try:
        done = subprocess.run(command, cwd=folder, env=settings, capture_output=True, stdin=subprocess.DEVNULL, timeout=seconds)
    except FileNotFoundError:
        raise Refused(f"{command[0]} is not installed on this computer.") from None
    except subprocess.TimeoutExpired:
        raise Refused(f"{command[0]} took longer than {seconds} seconds and was stopped.") from None
    if done.returncode not in ok:
        said = redact_secrets((done.stderr or done.stdout).decode("utf-8", "replace").strip())
        raise Refused(said[-2000:] or f"{command[0]} stopped with code {done.returncode}.")
    return done.stdout.decode("utf-8", "surrogateescape")


def git(folder, *args, **more):
    # a repository may name programs to run while git only reads: not here
    return run(folder, "git", "-c", "core.fsmonitor=false", "-c", "core.quotepath=false", "-c", "protocol.ext.allow=never", *args, **more)


def quiet(folder, *args):
    try:
        return git(folder, *args).strip()
    except Refused:
        return ""


def repository(folder):
    top = quiet(folder, "rev-parse", "--show-toplevel")
    if not top:
        raise Refused("This folder is not in a git repository, so there is nothing to compare with.")
    return Path(top)


def base_branch(top):
    """The branch that a pull request goes to."""
    head = quiet(top, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    names = [head.partition("/")[2]] if head else ["main", "master"]
    for name in names:
        for ref in (f"origin/{name}", name):
            if quiet(top, "rev-parse", "--verify", "--quiet", ref + "^{commit}"):
                return name, ref
    return "", ""


def github(url):
    """owner/name of a GitHub address, or nothing."""
    found = re.fullmatch(r"(?:https://(?:[^@/]+@)?|ssh://git@|git@)github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?", url)
    return found[1] if found else ""


def without_login(url):
    parts = urlsplit(url)
    return parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl() if parts.scheme in ("http", "https") else url


def uncommitted(top, folder):
    """{path: kind} of the changes in the folder. A file that moved is one deleted and one new file."""
    entries, found = git(top, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all", "--", str(folder)).split("\0"), {}
    for entry in filter(None, entries):
        code, path = entry[:2], entry[3:]
        conflict = "U" in code or code in ("AA", "DD")
        found[path] = "conflict" if conflict else "deleted" if not os.path.lexists(top / path) else KINDS.get(code.strip()[0], "changed")
    return found


def since(top, against):
    """The commit to compare with: the last one, or where this branch left the base branch."""
    if against != "branch":
        return "HEAD" if quiet(top, "rev-parse", "--verify", "--quiet", "HEAD") else quiet(top, "hash-object", "-t", "tree", "/dev/null")
    _, ref = base_branch(top)
    start = ref and quiet(top, "merge-base", "HEAD", ref)
    if not start:
        raise Refused("There is no main branch to compare with.")
    return start


def overview(folder, against=""):
    top = repository(folder)
    start, files = since(top, against), uncommitted(top, folder)
    if against == "branch":
        names = git(top, "diff", "--no-renames", "--name-status", "-z", start, "--", str(folder)).split("\0")
        files = {path: KINDS.get(code, "changed") for code, path in zip(names[::2], names[1::2])} | {p: k for p, k in files.items() if k in ("new", "conflict")}
    counts = {}
    for line in git(top, "diff", "--no-renames", "--no-ext-diff", "--no-textconv", "--numstat", "-z", start, "--", str(folder)).split("\0"):
        if line.count("\t") == 2:
            added, removed, path = line.split("\t")
            counts[path] = [int(added), int(removed)] if added != "-" else None
    base, ref = base_branch(top)
    branch, url = quiet(top, "symbolic-ref", "--short", "HEAD"), quiet(top, "remote", "get-url", "origin")
    ahead = quiet(top, "rev-list", "--count", f"{ref}..HEAD") if ref else ""
    return {"repository": str(top), "branch": branch, "base": base, "commits": int(ahead or 0), "remote": without_login(url), "github": github(url),
            "files": [{"path": p, "kind": k, "lines": counts.get(p)} for p, k in sorted(files.items())[:MAX_FILES]], "left_out": max(0, len(files) - MAX_FILES)}


def difference(folder, path, against=""):
    top = repository(folder)
    start = since(top, against)
    if path not in {f["path"] for f in overview(folder, against)["files"]}:
        raise Refused("This file has no changes any more.")
    look = ("--no-ext-diff", "--no-textconv", "--no-color")
    text = git(top, "diff", "--no-renames", *look, start, "--", path)
    if not text:  # git does not know the file yet
        text = git(top, "diff", *look, "--no-index", "--", "/dev/null", path, ok=(0, 1))
    shown = text.encode("utf-8", "replace").decode("utf-8")
    return {"diff": shown[:MAX_DIFF], "cut": len(shown) > MAX_DIFF}


def chosen(folder, paths):
    top = repository(folder)
    now = uncommitted(top, folder)
    if not paths:
        raise Refused("Choose at least one file.")
    if any(p not in now for p in paths):
        raise Refused("The files changed in the meantime. Look at the list again.")
    if any(now[p] == "conflict" for p in paths):
        raise Refused("A file has a merge conflict. Solve it first.")
    return top, now


def undo(folder, paths):
    top, now = chosen(folder, paths)
    head = quiet(top, "rev-parse", "--verify", "--quiet", "HEAD")
    with tempfile.TemporaryDirectory() as place:
        index = {"GIT_INDEX_FILE": str(Path(place) / "index"), "GIT_AUTHOR_NAME": "tqArena", "GIT_AUTHOR_EMAIL": "tqarena@localhost",
                 "GIT_COMMITTER_NAME": "tqArena", "GIT_COMMITTER_EMAIL": "tqarena@localhost"}
        if head:
            git(top, "read-tree", head, env=index)
        git(top, "add", "--all", "--force", "--", *paths, env=index)
        saved = git(top, "commit-tree", git(top, "write-tree", env=index).strip(), *(["-p", head] if head else []), "-m", "\n".join(["Undone in tqArena", "", *paths]), env=index).strip()
    name = f"{time.time_ns()}"
    git(top, "update-ref", UNDO_REF + name, saved)
    known = set(filter(None, git(top, "ls-tree", "-r", "-z", "--name-only", head, "--", *paths).split("\0"))) if head else set()
    if back := [p for p in paths if p in known]:
        git(top, "restore", "--source", head, "--staged", "--worktree", "--", *back)
    if new := [p for p in paths if p not in known]:
        git(top, "rm", "--cached", "--force", "--quiet", "--ignore-unmatch", "--", *new)
        for path in new:
            (top / path).unlink(missing_ok=True)
    return {"undo": name, "files": len(paths)}


def put_back(folder, name):
    top = repository(folder)
    ref = UNDO_REF + name
    saved = name.isdigit() and quiet(top, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    if not saved:
        raise Refused("These changes are not saved any more.")
    paths = git(top, "show", "-s", "--format=%b", saved).rstrip("\n").split("\n")
    if set(paths) & set(uncommitted(top, top)):
        raise Refused("One of these files was changed again. Commit or undo that first.")
    there = set(filter(None, git(top, "ls-tree", "-r", "-z", "--name-only", saved, "--", *paths).split("\0")))
    if there:
        git(top, "restore", "--source", saved, "--worktree", "--", *sorted(there))
    for path in set(paths) - there:
        (top / path).unlink(missing_ok=True)
    git(top, "update-ref", "-d", ref)
    return {"files": len(paths)}


def commit(folder, paths, message, branch=""):
    top, now = chosen(folder, paths)
    if not message.strip():
        raise Refused("Write what you changed.")
    if branch:
        git(top, "check-ref-format", "--branch", branch)
        git(top, "switch", "--create", branch)
    git(top, "add", "--all", "--force", "--", *paths)
    git(top, "commit", "--quiet", "--only", "-m", message.strip(), "--", *paths, seconds=120)  # the user's own checks may run here
    return {"commit": git(top, "rev-parse", "--short", "HEAD").strip(), "branch": quiet(top, "symbolic-ref", "--short", "HEAD")}


def pull_request(folder, title, text):
    state = overview(folder)
    top, branch, base = Path(state["repository"]), state["branch"], state["base"]
    if not state["github"]:
        raise Refused("The remote \"origin\" is not a GitHub repository.")
    if not branch or branch == base:
        raise Refused("Commit to a new branch first.")
    if not state["commits"]:
        raise Refused("There is no commit to send yet.")
    if not title.strip():
        raise Refused("Give the pull request a title.")
    git(top, "push", "--quiet", "--set-upstream", "origin", f"HEAD:refs/heads/{branch}", seconds=120)
    said = run(top, "gh", "pr", "create", "--repo", state["github"], "--base", base, "--head", branch, "--title", title.strip(), "--body", text, seconds=60)
    return {"url": next(iter(re.findall(r"https://\S+", said)), "")}


class Folder(BaseModel):
    folder: str


class Files(Folder):
    paths: list[str] = Field(max_length=MAX_FILES)


class Commit(Files):
    message: str = Field(max_length=20_000)
    branch: str = Field("", max_length=200)


class PutBack(Folder):
    undo: str = Field(max_length=40)


class PullRequest(Folder):
    title: str = Field(max_length=300)
    text: str = Field("", max_length=60_000)


def install(server):
    router, writing = APIRouter(prefix="/api/changes", dependencies=host_routes(server, "The changes of a folder need the owner's account")), asyncio.Lock()

    async def work(action, folder, *args):
        if server.team_manager.current_user():
            raise HTTPException(403, "The changes of a folder need the owner's account")
        try:
            place = agent_tools.resolve_workspace_dir(folder)
            return await asyncio.to_thread(action, place, *args)
        except (Refused, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(422, f"A file could not be changed: {exc.strerror}") from exc

    async def write(action, folder, *args):
        async with writing:
            return await work(action, folder, *args)

    @router.get("")
    async def listed(folder: str, against: str = ""):
        return await work(overview, folder, against)

    @router.get("/diff")
    async def one(folder: str, path: str, against: str = ""):
        return await work(difference, folder, path, against)

    @router.post("/undo")
    async def undone(body: Files):
        return await write(undo, body.folder, body.paths)

    @router.post("/put-back")
    async def restored(body: PutBack):
        return await write(put_back, body.folder, body.undo)

    @router.post("/commit")
    async def committed(body: Commit):
        return await write(commit, body.folder, body.paths, body.message, body.branch)

    @router.post("/pull-request")
    async def requested(body: PullRequest):
        return await write(pull_request, body.folder, body.title, body.text)

    server.app.include_router(router)
