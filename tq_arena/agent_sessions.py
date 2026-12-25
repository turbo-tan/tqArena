"""Session history of the coding apps on this computer: Claude Code, Codex, Antigravity and OpenCode.

The apps keep their sessions in files of their own. This module reads them and never writes there: it lists the sessions of
one folder, shows what was said, and copies a session into a tqArena chat. It never touches the login of an app; to go on
in the app itself the user gets the command that opens the session there.

One reader per app, all with the same two functions: `find()` lists sessions as `Session`, `read(session)` gives the
messages as (role, text). A new app is a new reader in READERS.
"""
import asyncio
import json
import os
import re
import shlex
import sqlite3
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, HTTPException

from . import agent_tools, chat_settings
from .local_owner import host_routes
from .redact import scrub_subprocess_env

HEAD_BYTES, TAIL_BYTES = 256 * 1024, 64 * 1024
MAX_LINE = 4 * 1024 * 1024       # a longer line holds pictures or a tool result, never something that was typed
MAX_READ = 64 * 1024 * 1024      # of a long session only the end is read
MAX_MESSAGES = 200
MAX_TEXT = 20_000
MAX_CONTINUE = 60_000            # characters that go into a new chat, about 15,000 tokens: small enough for a local model
TITLE = 90


@dataclass
class Session:
    app: str
    id: str
    folder: str
    title: str
    updated: float
    where: str = ""              # the file, for readers that have one per session


def home():
    return Path.home()


def short(text):
    text = " ".join(str(text or "").split())
    return text if len(text) <= TITLE else text[:TITLE - 3].rstrip() + "..."


def seconds(value):
    """ISO text, seconds or milliseconds to seconds."""
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e11 else float(value)
    try:
        return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", str(value)).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def records(data):
    for line in data.splitlines():
        if not line.startswith(b"{") or len(line) > MAX_LINE:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def ends(path):
    """The first and the last part of a file: enough for the folder and the title, however long the session is."""
    with open(path, "rb") as file:
        size = os.fstat(file.fileno()).st_size
        head = file.read(HEAD_BYTES)
        if size <= HEAD_BYTES:
            return head, b""
        file.seek(max(HEAD_BYTES, size - TAIL_BYTES))
        return head, file.read()


def all_records(path):
    """Every record of a file; of a very long one the records of its last part."""
    with open(path, "rb") as file:
        size = os.fstat(file.fileno()).st_size
        if size > MAX_READ:
            file.seek(size - MAX_READ)
            file.readline(MAX_LINE)
        while line := file.readline(MAX_LINE + 1):
            if len(line) > MAX_LINE:
                while line and not line.endswith(b"\n"):
                    line = file.readline(MAX_LINE)
                continue
            yield from records(line)


def database(path):
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
    db.row_factory = sqlite3.Row
    return db


# What an app writes into the user's side by itself. It is not something the user typed.
APP_BLOCKS = re.compile(r"<(system-reminder|local-command-caveat|local-command-stdout|local-command-stderr|command-name|command-message|"
                        r"command-args|task-notification|codex_internal_context|recommended_plugins|environment_context|user_instructions|permissions instructions|"
                        r"INSTRUCTIONS|ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE)\b[^>]*>.*?</\1>", re.S)
APP_STARTS = ("# AGENTS.md instructions", "Caveat: The messages below", "[Request interrupted", "This session is being continued from a previous")


def typed(text):
    text = APP_BLOCKS.sub("", str(text or ""))
    text = re.sub(r"</?(USER_REQUEST|pasted_content|image)\b[^>]*>", "", text).strip()
    return "" if text.startswith(APP_STARTS) else text


def blocks(content, kinds):
    if isinstance(content, str):
        return content
    return "\n\n".join(b["text"] for b in content if isinstance(b, dict) and b.get("type") in kinds and isinstance(b.get("text"), str)) \
        if isinstance(content, list) else ""


class Claude:
    name = "Claude Code"

    @staticmethod
    def command(sid):
        return ["claude", "--resume", sid]

    @staticmethod
    def message(record):
        message = record.get("message")
        if record.get("type") not in ("user", "assistant") or record.get("isSidechain") or record.get("isMeta") \
                or record.get("isCompactSummary") or not isinstance(message, dict):
            return None
        text = blocks(message.get("content"), ("text",))
        return record["type"], typed(text) if record["type"] == "user" else text.strip()

    def find(self):
        root = home() / ".claude" / "projects"
        for path in root.glob("*/*.jsonl"):
            try:
                changed, (head, tail) = path.stat().st_mtime, ends(path)
            except OSError:
                continue
            folder = first = named = own = ""
            script = False
            for record in (*records(head), *records(tail)):
                folder = folder or str(record.get("cwd") or "")
                script = script or str(record.get("entrypoint") or "").startswith("sdk")
                own = record.get("customTitle") or own
                named = record.get("aiTitle") or named
                if not first and (said := self.message(record)) and said[0] == "user":
                    first = said[1]
            if folder and not script and (own or named or first):  # a program's runs (claude -p) would bury the person's own
                yield Session("claude", path.stem, folder, short(own or named or first), changed, str(path))

    def read(self, session):
        yield from filter(None, map(self.message, all_records(session.where)))


class Codex:
    name = "Codex"

    @staticmethod
    def command(sid):
        return ["codex", "resume", sid]

    def find(self):
        path = home() / ".codex" / "state_5.sqlite"
        if not path.is_file():
            return
        db = database(path)
        try:
            rows = db.execute("SELECT id, rollout_path, cwd, title, first_user_message, updated_at FROM threads "
                              "WHERE archived = 0 AND source NOT LIKE '%subagent%' AND source != 'exec'").fetchall()
        finally:
            db.close()
        for row in rows:
            title = typed(row["title"]) or typed(row["first_user_message"])
            if title and row["cwd"]:
                yield Session("codex", row["id"], row["cwd"], short(title), seconds(row["updated_at"]), row["rollout_path"] or "")

    def read(self, session):
        path = Path(session.where)
        # Codex packs its older sessions; only its own folder is read, whatever its database says.
        if not path.is_file() and path.with_name(path.name + ".zst").is_file():
            raise ValueError("Codex has packed this session. Open it once in Codex, then it can be read here.")
        if (home() / ".codex").resolve() not in path.resolve().parents:
            raise ValueError("The file of this session is not in the folder of Codex.")
        for record in all_records(path):
            item = record.get("payload")
            if record.get("type") != "response_item" or not isinstance(item, dict) or item.get("type") != "message":
                continue
            if item.get("role") == "user":
                yield "user", "\n\n".join(filter(None, (typed(b.get("text")) for b in item.get("content") or [] if isinstance(b, dict))))
            elif item.get("role") == "assistant":
                yield "assistant", blocks(item.get("content"), ("output_text",)).strip()


class Antigravity:
    name = "Antigravity"

    @staticmethod
    def command(sid):
        return ["agy", "--conversation", sid]

    @staticmethod
    def log(sid):
        return home() / ".gemini" / "antigravity-cli" / "brain" / sid / ".system_generated" / "logs" / "transcript.jsonl"

    @staticmethod
    def message(record):
        if record.get("type") == "USER_INPUT" and record.get("source") == "USER_EXPLICIT":
            return "user", typed(record.get("content"))
        if record.get("type") == "PLANNER_RESPONSE":
            return "assistant", str(record.get("content") or "").strip()
        return None

    def find(self):
        path = home() / ".gemini" / "antigravity-cli" / "conversation_summaries.db"
        if not path.is_file():
            return
        db = database(path)
        try:
            rows = db.execute("SELECT conversation_id, title, preview, last_modified_time, workspace_uris FROM conversation_summaries "
                              "WHERE COALESCE(parent_conversation_id, '') = ''").fetchall()
        finally:
            db.close()
        for row in rows:
            sid = row["conversation_id"]
            try:
                folders = [unquote(urlsplit(uri).path) for uri in json.loads(row["workspace_uris"] or "[]") if str(uri).startswith("file:")]
                log = self.log(sid)
                if not re.fullmatch(r"[\w-]+", sid) or not folders or not log.is_file():
                    continue
                title = row["title"] or typed(row["preview"])
                if not title:
                    said = map(self.message, records(ends(log)[0]))
                    title = next((s[1] for s in said if s and s[0] == "user" and s[1]), "")
            except (OSError, ValueError):
                continue
            if title:
                for folder in folders:
                    yield Session("antigravity", sid, folder, short(title), seconds(row["last_modified_time"]), str(log))

    def read(self, session):
        yield from filter(None, map(self.message, all_records(session.where)))


class OpenCode:
    name = "OpenCode"

    @staticmethod
    def command(sid):
        return ["opencode", "--session", sid]

    @staticmethod
    def path():
        return home() / ".local" / "share" / "opencode" / "opencode.db"

    def find(self):
        if not self.path().is_file():
            return
        db = database(self.path())
        try:
            rows = db.execute("SELECT id, directory, title, time_updated FROM session WHERE parent_id IS NULL").fetchall()
        finally:
            db.close()
        for row in rows:
            if row["directory"] and row["title"]:
                yield Session("opencode", row["id"], row["directory"], short(row["title"]), seconds(row["time_updated"]))

    def read(self, session):
        db = database(self.path())
        try:
            rows = db.execute("SELECT m.id, json_extract(m.data, '$.role') AS role, p.data FROM message m JOIN part p ON p.message_id = m.id "
                              "WHERE m.session_id = ? AND json_extract(p.data, '$.type') = 'text' ORDER BY m.time_created, m.id, p.id",
                              (session.id,)).fetchall()
        finally:
            db.close()
        for row in rows:
            part = json.loads(row["data"])
            if row["role"] in ("user", "assistant") and not part.get("synthetic") and not part.get("ignored"):
                yield row["role"], typed(part.get("text")) if row["role"] == "user" else str(part.get("text") or "").strip()


READERS = {"claude": Claude(), "codex": Codex(), "antigravity": Antigravity(), "opencode": OpenCode()}


def places(folder):
    """The folder and, in a git project, all its working copies: a session of one of them belongs to the project."""
    found = [Path(folder)]
    try:
        git_env = scrub_subprocess_env(keep_git_auth=True)
        out = subprocess.run(["git", "-C", str(folder), "-c", "core.fsmonitor=false", "-c", "protocol.ext.allow=never", "worktree", "list", "--porcelain"], capture_output=True, text=True, timeout=5, env=git_env)
        top = subprocess.run(["git", "-C", str(folder), "-c", "core.fsmonitor=false", "-c", "protocol.ext.allow=never", "rev-parse", "--show-toplevel"], capture_output=True, text=True, timeout=5, env=git_env)
        if out.returncode == 0 and top.returncode == 0 and Path(top.stdout.strip()) == Path(folder):
            found += [Path(line[9:]) for line in out.stdout.splitlines() if line.startswith("worktree ")]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return list(dict.fromkeys(map(str, found)))


def inside(folder, roots):
    folder = os.path.normpath(folder)
    return any(folder == root or folder.startswith(root + os.sep) for root in roots)


def sessions(folder):
    """Newest first, and the apps whose sessions could not be read."""
    roots, found, failed = places(folder), {}, []
    for app, reader in READERS.items():
        try:
            for session in reader.find():
                if inside(session.folder, roots):
                    found.setdefault((app, session.id), session)
        except (OSError, sqlite3.Error):
            failed.append(reader.name)
    return sorted(found.values(), key=lambda s: -s.updated), failed


def messages(session):
    """What was said, oldest first: an answer that came in pieces is one message. The last MAX_MESSAGES, and how many are left out."""
    turns = []
    for role, text in READERS[session.app].read(session):
        if not text:
            continue
        if turns and turns[-1][0] == role == "assistant":
            turns[-1][1].append(text)
        else:
            turns.append((role, [text]))
    said = [{"role": role, "content": "\n\n".join(parts)} for role, parts in turns]
    for message in said:
        if len(message["content"]) > MAX_TEXT:
            message["content"] = message["content"][:MAX_TEXT].rstrip() + "\n\n[The rest of this message was left out.]"
    return said[-MAX_MESSAGES:], max(0, len(said) - MAX_MESSAGES)


def handover(said):
    """What a new chat starts with: the first request, and as much of the end as fits."""
    kept, room = [], MAX_CONTINUE - len(said[0]["content"])
    for message in reversed(said[1:]):
        room -= len(message["content"])
        if room < 0 and kept:
            break
        kept.append(message)
    dropped = len(said) - 1 - len(kept)
    first = dict(said[0])
    if dropped:
        first["content"] += f"\n\n[{dropped} later messages of this session were left out here.]"
    return [first, *reversed(kept)]


def shown(session):
    reader = READERS[session.app]
    return {"app": session.app, "app_name": reader.name, "id": session.id, "title": session.title, "updated": session.updated,
            "folder": session.folder, "command": f"cd {shlex.quote(session.folder)} && {shlex.join(reader.command(session.id))}"}


def install(server):
    router = APIRouter(prefix="/api/agent-sessions", dependencies=host_routes(server, "Session history needs the owner's account"))

    def owner():
        # The sessions are files of the person who runs tqArena, so only the owner may see them.
        if server.team_manager.current_user():
            raise HTTPException(403, "Session history needs the owner's account")

    def checked(folder):
        try:
            return agent_tools.resolve_workspace_dir(folder)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    async def one(app, sid, folder):
        owner()
        if app not in READERS:
            raise HTTPException(404, "Unknown app")
        found, _ = await asyncio.to_thread(sessions, checked(folder))
        session = next((s for s in found if (s.app, s.id) == (app, sid)), None)
        if not session:
            raise HTTPException(404, "This session is not there any more.")
        try:
            said, left_out = await asyncio.to_thread(messages, session)
        except (OSError, sqlite3.Error, ValueError) as exc:
            raise HTTPException(422, str(exc) if isinstance(exc, ValueError) else "This session could not be read.") from exc
        return session, said, left_out

    @router.get("")
    async def listed(folder: str):
        owner()
        found, failed = await asyncio.to_thread(sessions, checked(folder))
        return {"sessions": [shown(s) for s in found], "failed": failed}

    @router.get("/{app}/{sid}")
    async def opened(app: str, sid: str, folder: str):
        session, said, left_out = await one(app, sid, folder)
        return {**shown(session), "messages": said, "left_out": left_out}

    @router.post("/{app}/{sid}/continue")
    async def go_on(app: str, sid: str, folder: str, engine: str = "", model: str = ""):
        """A new chat with the messages of the session. The project folder starts read-only, whatever the app was allowed to do."""
        session, said, _ = await one(app, sid, folder)
        if not said:
            raise HTTPException(422, "Nothing was said in this session.")
        store = server.get_store()
        chat = store.import_session({"version": 1, "session": {"title": session.title, "panes": [
            {"engine": engine, "model": model, "history": handover(said)}]}})["id"]
        mode = "off" if chat_settings.FOLDER in chat_settings.off_tools(server.load_config()) else "readonly"
        store.control_put(chat_settings.NAMESPACE, chat, {"id": chat, "workdir": str(checked(folder)), "workspace_mode": mode})
        return {"id": chat}

    server.app.include_router(router)
