"""One working copy of the project for a chat, so that two chats can not change the same files.

A copy is a git worktree in <project>/.tqarena/copies/<name> with a branch of its own. git itself is told to leave the
folder .tqarena out (info/exclude), so it shows up in no commit. The project folder that a copy came from is kept in the git
settings of the repository (tqarena-copy.<name>.folder). Only the owner can make, bring back or remove a copy.

No work is lost: a copy with changes that are not committed is not removed, and a branch that is not merged stays.
"""
import asyncio
import re
import shutil
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import agent_tools, chat_settings
from .changes import Refused, git, quiet, repository, uncommitted
from .local_owner import host_routes

PLACE = Path(".tqarena", "copies")
MAX_NAMES = 5


def name_of(top):
    """The name of the copy, or nothing for a folder that is no copy of tqArena."""
    return top.name if top.parent.parts[-2:] == PLACE.parts and quiet(top, "config", f"tqarena-copy.{top.name}.folder") else ""


def branch_of(top):
    return quiet(top, "symbolic-ref", "--short", "HEAD")


def source_of(top):
    source = Path(git(top, "config", f"tqarena-copy.{top.name}.folder").rstrip("\n"))
    if not source.is_dir():
        raise Refused(f"The folder {source}, where this copy came from, is gone.")
    return agent_tools.resolve_workspace_dir(source)


def ignored(top):
    """Files that git leaves out, such as installed packages. They go away with the copy."""
    found = git(top, "ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z").split("\0")
    return [f for f in found if f]


def describe(top, main):
    left_out = ignored(top)
    return {"name": top.name, "folder": str(top), "branch": branch_of(top), "unsaved": len(uncommitted(top, top)),
            "commits": int(quiet(top, "rev-list", "--count", f"{main}..HEAD") or 0), "ignored": left_out[:MAX_NAMES], "ignored_count": len(left_out)}


def copies(top):
    """Every copy of this project that still exists."""
    found = []
    for line in git(top, "worktree", "list", "--porcelain").splitlines():
        folder = Path(line[9:]) if line.startswith("worktree ") else None
        if folder and folder.is_dir() and name_of(folder):
            found.append(folder)
    return found


def state(folder):
    top = repository(folder)
    copy = name_of(top)
    source = source_of(top) if copy else folder
    home = repository(source)
    main = quiet(home, "rev-parse", "--verify", "HEAD")
    return {"source": str(source), "source_branch": branch_of(home), "source_unsaved": len(uncommitted(home, home)), "can_copy": bool(main),
            "copy": describe(top, main) if copy else None, "others": [describe(c, main) for c in copies(home) if c != top] if main else []}


def make(folder, name):
    top = repository(folder)
    if name_of(top):
        raise Refused("This chat has a copy of its own already.")
    if not quiet(top, "rev-parse", "--verify", "HEAD"):
        raise Refused("Make the first commit in this folder, then a copy can start from it.")
    agent_tools.resolve_workspace_dir(top)  # the copy is inside the repository, so the repository has to be allowed
    exclude = Path(top, git(top, "rev-parse", "--git-path", "info/exclude").rstrip("\n"))
    line = f"/{PLACE.parts[0]}/"
    known = exclude.read_text() if exclude.is_file() else ""
    if line not in known.splitlines():
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text(known + ("" if not known or known.endswith("\n") else "\n") + line + "\n")
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or "chat"
    number, wanted = 1, slug
    while (top / PLACE / wanted).exists() or quiet(top, "rev-parse", "--verify", "--quiet", f"refs/heads/chat/{wanted}"):
        number += 1
        wanted = f"{slug}-{number}"
    place = top / PLACE / wanted
    git(top, "worktree", "add", "--quiet", "-b", f"chat/{wanted}", str(place), "HEAD", seconds=600)
    git(top, "config", f"tqarena-copy.{wanted}.folder", str(folder))
    inside = place / folder.relative_to(top)
    return {"folder": str(inside if inside.is_dir() else place), "branch": f"chat/{wanted}"}


def committed_copy(folder):
    top = repository(folder)
    if not name_of(top):
        raise Refused("This folder is not a copy that tqArena made.")
    if uncommitted(top, top):
        raise Refused("This copy has changes that are not committed. Commit or undo them in Changes first.")
    return top, source_of(top)


def bring_back(folder):
    """Merge the branch of the copy into what the project folder has now. A conflict changes nothing."""
    top, source = committed_copy(folder)
    home, work = repository(source), git(top, "rev-parse", "HEAD").strip()
    count = int(git(home, "rev-list", "--count", f"HEAD..{work}"))
    if not count:
        raise Refused("There is no new commit in this copy.")
    if quiet(home, "rev-parse", "--verify", "--quiet", "MERGE_HEAD"):
        raise Refused("A merge is open in the project folder. Finish it first.")
    try:
        git(home, "merge", "--no-edit", "-m", f"Merge {branch_of(top) or top.name}", work, seconds=120)
    except Refused as exc:
        if not quiet(home, "rev-parse", "--verify", "--quiet", "MERGE_HEAD"):
            raise
        clash = quiet(home, "diff", "--name-only", "--diff-filter=U").splitlines()
        git(home, "merge", "--abort")
        raise Refused("Both places changed the same lines, so nothing was brought back: " + ", ".join(clash[:MAX_NAMES])
                      + ". Ask the model in this chat to merge " + (branch_of(home) or "the project's branch") + " and solve it here.") from exc
    return {"commits": count, "branch": branch_of(home)}


def remove(folder, used):
    top, source = committed_copy(folder)
    if any(place == top or top in place.parents for place in used):
        raise Refused("A chat still works in this copy.")
    home, branch = repository(source), branch_of(top)
    if not branch and not git(top, "for-each-ref", "--contains", "HEAD", "refs/heads", "refs/tags").strip():
        raise Refused("The last commit of this copy is on no branch. Give it one first.")
    git(home, "worktree", "remove", str(top), seconds=120)
    quiet(home, "config", "--remove-section", f"tqarena-copy.{top.name}")
    kept = branch
    if branch and quiet(home, "rev-list", "--count", f"HEAD..refs/heads/{branch}") == "0":
        quiet(home, "branch", "-D", branch)  # every commit is in the project folder: nothing is lost
        kept = ""
    for empty in (top.parent, top.parent.parent):
        if empty.is_dir() and not any(empty.iterdir()):
            shutil.rmtree(empty)
    return {"source": str(source), "kept_branch": kept}


class Place(BaseModel):
    folder: str = Field(max_length=4096)


class Named(Place):
    name: str = Field("", max_length=300)


def install(server):
    router, one_at_a_time = APIRouter(prefix="/api/copies", dependencies=host_routes(server, "A copy of a project folder needs the owner's account")), asyncio.Lock()

    async def work(action, folder, *args):
        if server.team_manager.current_user():
            raise HTTPException(403, "A copy of a project folder needs the owner's account")
        try:
            async with one_at_a_time:
                return await asyncio.to_thread(action, agent_tools.resolve_workspace_dir(folder), *args)
        except (Refused, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(422, f"A file could not be changed: {exc.strerror}") from exc

    @router.get("")
    async def shown(folder: str):
        return await work(state, folder)

    @router.post("")
    async def made(body: Named):
        return await work(make, body.folder, body.name)

    @router.post("/bring-back")
    async def brought(body: Place):
        return await work(bring_back, body.folder)

    @router.post("/remove")
    async def removed(body: Place):
        chats = server.get_store().control_list(chat_settings.NAMESPACE, 100_000)
        used = [Path(c["workdir"]) for c in chats if c.get("workdir") and c.get("workspace_mode", "off") != "off"]
        return await work(remove, body.folder, used)

    server.app.include_router(router)
