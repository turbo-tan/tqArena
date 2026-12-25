"""Is the commit that an agent reports really there? Only looked up: git runs without a shell, without the network and without
programs of the repository. The project folder of a task is the one of its coding session, or a repository with the name of its
project among the folders that tqArena offers."""
import os
import re
from pathlib import Path

from . import changes
from .agent_tools import PROJECT_PLACES, resolve_workspace_dir

OFFLINE = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none", "GIT_NO_REPLACE_OBJECTS": "1"}


def _named(project):
    """Repositories called like the project."""
    name = (project or "").strip().lower()
    roots = [Path(os.path.expanduser(p)) for p in os.getenv("TQ_ARENA_WORKSPACES", "").split(":") if p.strip()]
    places = roots or [Path.home(), *(Path.home() / place for place in PROJECT_PLACES)]
    for place in places if name else []:
        try:
            yield from (folder for folder in (place, *place.iterdir()) if folder.name.lower() == name and (folder / ".git").exists())
        except OSError:
            continue


def folders(card, session):
    found = []
    for folder in ((session or {}).get("project"), *_named(card.get("project"))):
        try:
            if folder and os.path.isabs(folder) and (top := changes.repository(resolve_workspace_dir(folder))) not in found:
                found.append(top)
        except (ValueError, OSError, changes.Refused):  # on another computer, not allowed or no repository
            continue
    return found


def problem(card, session=None):
    """Why this computer cannot say that the commit of the task exists. Empty when it does."""
    commit, places = (card.get("commit") or "").strip(), folders(card, session)
    if not places:
        return "tqArena has no project folder of this task to look up the commit"
    if re.fullmatch(r"[0-9a-fA-F]{7,64}", commit):
        for top in places:
            try:
                changes.git(top, "cat-file", "-e", commit + "^{commit}", env=OFFLINE, seconds=3)
                return ""
            except changes.Refused:
                continue
    return f"There is no commit {commit[:64]!r} in the project folder {places[0].name}. Record the full number of the right one with update_task"
