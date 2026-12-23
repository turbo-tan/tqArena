"""Single-writer DuckDB history with stable message branches and legacy import."""

import json
import math
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Protocol

from .room_store import RoomStore, ROOM_SCHEMA
from .control_store import ControlStore, CONTROL_SCHEMA
from .document_store import DocumentStore, DOCUMENT_SCHEMA
from .ops_store import OpsStore
from .notebook_store import NotebookStore, NOTEBOOK_SCHEMA


def validate_params(params):
    if not isinstance(params, dict):
        raise ValueError("Parameters must be an object")
    ranges = {
        "temperature": (0, 5), "top_p": (0, 1), "top_k": (0, None),
        "max_tokens": (1, None), "seed": (None, None),
        "thinking_budget": (0, None), "max_tool_rounds": (0, 10),
    }
    integers = {"top_k", "max_tokens", "seed", "thinking_budget", "max_tool_rounds"}
    for key, (low, high) in ranges.items():
        value = params.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"Invalid numeric parameter: {key}")
        if key in integers and not isinstance(value, int):
            raise ValueError(f"{key} must be an integer")
        if low is not None and value < low or high is not None and value > high:
            raise ValueError(f"Parameter out of range: {key}")
    if "thinking" in params and not isinstance(params["thinking"], bool):
        raise ValueError("Thinking must be boolean")
    effort = params.get("reasoning_effort")
    if effort not in (None, "", "none", "minimal", "low", "medium", "high", "xhigh", "auto"):
        raise ValueError("Invalid reasoning effort")
    if "system" in params and not isinstance(params["system"], str):
        raise ValueError("System prompt must be text")
    return params


def validate_import_message(message):
    if message.get("role") not in ("user", "assistant", "tool", "system"):
        raise ValueError("Invalid message role")
    for key in ("content", "reasoning"):
        if key in message and not isinstance(message[key], (str, type(None))):
            raise ValueError(f"Message {key} must be text")
    if "status" in message and not isinstance(message["status"], str):
        raise ValueError("Invalid message status")
    if "tool_calls" in message:
        calls = message["tool_calls"]
        if message["role"] != "assistant" or not isinstance(calls, list) or len(calls) > 100:
            raise ValueError("Invalid tool calls")
        seen = set()
        for call in calls:
            if not isinstance(call, dict) or call.get("type", "function") != "function":
                raise ValueError("Invalid tool call")
            cid, function = call.get("id"), call.get("function")
            if not isinstance(cid, str) or not cid or cid in seen or not isinstance(function, dict):
                raise ValueError("Invalid tool call ID or function")
            if not isinstance(function.get("name"), str) or not function["name"] or not isinstance(function.get("arguments"), str):
                raise ValueError("Invalid tool call function")
            seen.add(cid)
    if "tool_call_id" in message and (not isinstance(message["tool_call_id"], str) or not message["tool_call_id"]):
        raise ValueError("Invalid tool result ID")
    attachments = message.get("attachments", [])
    if not isinstance(attachments, list) or len(attachments) > 20:
        raise ValueError("Invalid attachment references")
    for attachment in attachments:
        if not isinstance(attachment, dict) or not isinstance(attachment.get("id"), str) or not attachment["id"]:
            raise ValueError("Invalid attachment reference")
        for key in ("name", "mime", "text", "url"):
            if key in attachment and not isinstance(attachment[key], str):
                raise ValueError("Invalid attachment metadata")
        size = attachment.get("size", 0)
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValueError("Invalid attachment size")

SCHEMA = [
    "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, title TEXT, created DOUBLE, updated DOUBLE)",
    "CREATE TABLE IF NOT EXISTS panes (session_id TEXT, pane INTEGER, engine TEXT, model TEXT, params JSON, PRIMARY KEY(session_id,pane))",
    "CREATE TABLE IF NOT EXISTS messages (session_id TEXT,pane INTEGER,seq INTEGER,role TEXT,content TEXT,reasoning TEXT,created DOUBLE,PRIMARY KEY(session_id,pane,seq))",
    "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY,ts DOUBLE,session_id TEXT,group_id TEXT,pane INTEGER,engine TEXT,engine_name TEXT,model TEXT,prompt TEXT,params JSON,tools JSON,metrics JSON,error TEXT,reasoning TEXT,content TEXT)",
    "CREATE TABLE IF NOT EXISTS pane_heads(session_id TEXT,pane_id TEXT,pane INTEGER,engine TEXT,model TEXT,params JSON,head_id TEXT,PRIMARY KEY(session_id,pane_id))",
    "CREATE TABLE IF NOT EXISTS graph_messages(id TEXT PRIMARY KEY,session_id TEXT,pane_id TEXT,parent_id TEXT,body JSON,created DOUBLE)",
    "CREATE TABLE IF NOT EXISTS request_runs(request_id TEXT PRIMARY KEY,id TEXT UNIQUE,session_id TEXT,pane_id TEXT,status TEXT,body JSON)",
    "CREATE TABLE IF NOT EXISTS arena_migrations(name TEXT PRIMARY KEY)",
    "CREATE TABLE IF NOT EXISTS artifact_revisions(id TEXT PRIMARY KEY,session_id TEXT,pane_id TEXT,message_id TEXT,src TEXT,title TEXT,created DOUBLE)",
]


class ConversationStore(Protocol):
    def control_get(self, namespace: str, key: str) -> dict | None: ...
    def control_put(self, namespace: str, key: str, body: dict) -> None: ...
    def control_put_if_absent(self, namespace: str, key: str, body: dict) -> bool: ...
    def control_list(self, namespace: str, limit: int = 1000) -> list[dict]: ...
    def control_delete(self, namespace: str, key: str) -> None: ...
    def control_event(self, owner: str, body: dict) -> int: ...
    def control_events(self, owner: str, after: int = 0, limit: int = 200) -> list[dict]: ...
    def start_room_run(self, rid: str, author: str, run_id: str, reply_to: str | None) -> dict: ...
    def checkpoint_room_run(self, run_id: str, content: str, reasoning: str) -> None: ...
    def finish_room_run(self, rid: str, run: dict, status: str, kind: str, stored: str, mentions: list) -> dict: ...
    def create_room(self, settings: dict, session_id: str | None = None, clone_participants_from: str | None = None) -> dict: ...
    def delete_room(self, rid: str) -> bool: ...
    def rooms(self) -> list[dict]: ...
    def room(self, rid: str) -> dict | None: ...
    def update_room_settings(self, rid: str, settings: dict) -> None: ...
    def put_room_participant(self, rid: str, participant: dict) -> None: ...
    def append_room_message(self, rid: str, author: str, kind: str, content: str, **kwargs) -> dict: ...
    def room_decision(self, rid: str, after_seq: int, stage: str, body: dict, ms: float = 0) -> None: ...
    def room_decisions(self, rid: str) -> list[dict]: ...
    def set_room_cursor(self, rid: str, slug: str, seq: int) -> None: ...
    def session(self, session_id: str) -> dict | None: ...
    def sessions(self, limit: int = 100, query: str = "") -> list[dict]: ...
    def record_run(self, run: dict) -> None: ...
    def create_document(self, doc: dict, passages: list) -> None: ...
    def documents(self) -> list[dict]: ...
    def document(self, did: str) -> dict | None: ...
    def document_passages(self, did: str) -> list[dict]: ...
    def delete_document(self, did: str) -> str | None: ...
    def put_document_vectors(self, did: str, engine_id: str, model: str, dims: int, count: int, blob: bytes) -> None: ...
    def document_vectors(self, did: str, engine_id: str) -> dict | None: ...
    def set_passage_categories(self, did: str, rows: list) -> None: ...


class DuckDBStore(RoomStore, ControlStore, DocumentStore, NotebookStore, OpsStore):
    def __init__(self, path: Path, import_jsonl: Path | None = None):
        import duckdb

        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and not Path(str(path) + ".pre-graph-v1.bak").exists():
            probe = duckdb.connect(str(path), read_only=True)
            migrated = probe.execute(
                "SELECT count(*) FROM information_schema.tables WHERE table_name='arena_migrations'"
            ).fetchone()[0]
            probe.close()
            if not migrated:
                backup = Path(str(path) + ".pre-graph-v1.bak")
                shutil.copy2(path, backup)
                wal = Path(str(path) + ".wal")
                if wal.exists():
                    shutil.copy2(wal, Path(str(backup) + ".wal"))
        self._db = duckdb.connect(str(path))
        self._data_dir = path.parent
        self._lock = threading.RLock()
        with self._lock:
            for stmt in SCHEMA:
                self._db.execute(stmt)
            self._migrate()
            self._db.execute(
                "UPDATE request_runs SET status='interrupted' WHERE status='running'"
            )
            for mid, body in self._db.execute(
                "SELECT id,body FROM graph_messages WHERE json_extract_string(body,'$.status')='running'"
            ).fetchall():
                message = json.loads(body)
                message["status"] = "interrupted"
                self._db.execute(
                    "UPDATE graph_messages SET body=? WHERE id=?",
                    [json.dumps(message), mid],
                )
            empty = self._db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        if empty and import_jsonl and import_jsonl.exists():
            for line in import_jsonl.read_text().splitlines():
                try:
                    r = json.loads(line)
                    r.setdefault("session_id", None)
                    r["group_id"] = r.pop("group", None)
                    self.record_run(r)
                except (json.JSONDecodeError, KeyError):
                    continue

    def _migrate(self):
        for statement in CONTROL_SCHEMA:
            self._db.execute(statement)
        for statement in ROOM_SCHEMA:
            self._db.execute(statement)
        self._db.execute(
            "ALTER TABLE room_messages ADD COLUMN IF NOT EXISTS attachments JSON DEFAULT '[]'"
        )
        for statement in DOCUMENT_SCHEMA:
            self._db.execute(statement)
        for statement in NOTEBOOK_SCHEMA:
            self._db.execute(statement)
        self._ops_init(self._data_dir)
        if self._db.execute(
            "SELECT 1 FROM arena_migrations WHERE name='graph-v1'"
        ).fetchone():
            return
        self._db.execute("BEGIN")
        try:
            for sid, pane, engine, model, params in self._db.execute(
                "SELECT * FROM panes"
            ).fetchall():
                pid = f"legacy-{pane}"
                parent = None
                rows = self._db.execute(
                    "SELECT seq,role,content,reasoning,created FROM messages WHERE session_id=? AND pane=? ORDER BY seq",
                    [sid, pane],
                ).fetchall()
                for seq, role, content, reasoning, created in rows:
                    mid = uuid.uuid5(
                        uuid.NAMESPACE_URL, f"arena:{sid}:{pane}:{seq}"
                    ).hex
                    body = dict(
                        id=mid,
                        parent_id=parent,
                        role=role,
                        content=content,
                        reasoning=reasoning,
                        status="completed",
                    )
                    self._db.execute(
                        "INSERT INTO graph_messages VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                        [mid, sid, pid, parent, json.dumps(body), created],
                    )
                    parent = mid
                self._db.execute(
                    "INSERT INTO pane_heads VALUES (?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                    [sid, pid, pane, engine, model, params, parent],
                )
            self._db.execute("INSERT INTO arena_migrations VALUES ('graph-v1')")
            self._db.execute("COMMIT")
        except Exception:
            self._db.execute("ROLLBACK")
            raise

    def _q(self, sql, args=()):
        with self._lock:
            cur = self._db.execute(sql, args)
            cols = [d[0] for d in cur.description] if cur.description else []
            return [dict(zip(cols, row)) for row in cur.fetchall()] if cols else []

    def close(self):
        with self._lock:
            self._db.close()

    def history(self, sid, pid, head=None):
        with self._lock:
            if head is None:
                p = self._q(
                    "SELECT head_id FROM pane_heads WHERE session_id=? AND pane_id=?",
                    [sid, pid],
                )
                head = p[0]["head_id"] if p else None
            rows = self._q(
                "SELECT id,parent_id,body FROM graph_messages WHERE session_id=? AND pane_id=?",
                [sid, pid],
            )
            by_id = {r["id"]: r for r in rows}
            out, seen = [], set()
            while head:
                if head in seen or head not in by_id:
                    raise ValueError("Invalid conversation branch")
                seen.add(head)
                r = by_id[head]
                out.append(json.loads(r["body"]))
                head = r["parent_id"]
            return out[::-1]

    def begin_turn(
        self,
        *,
        session_id,
        pane_id,
        pane,
        engine,
        model,
        params,
        user,
        attachments=None,
        parent_message_id=None,
        explicit_parent=False,
    ):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                now = time.time()
                self._db.execute(
                    "INSERT INTO sessions VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET updated=excluded.updated",
                    [session_id, str(user)[:80], now, now],
                )
                rows = self._q(
                    "SELECT head_id FROM pane_heads WHERE session_id=? AND pane_id=?",
                    [session_id, pane_id],
                )
                parent = (
                    parent_message_id
                    if explicit_parent
                    else (rows[0]["head_id"] if rows else None)
                )
                if parent and not self._q(
                    "SELECT id FROM graph_messages WHERE id=? AND session_id=? AND pane_id=?",
                    [parent, session_id, pane_id],
                ):
                    raise ValueError("Parent message is not in this pane")
                mid = uuid.uuid4().hex
                body = dict(
                    id=mid,
                    parent_id=parent,
                    role="user",
                    content=user,
                    attachments=attachments or [],
                    status="completed",
                )
                self._db.execute(
                    "INSERT INTO graph_messages VALUES (?,?,?,?,?,?)",
                    [mid, session_id, pane_id, parent, json.dumps(body), now],
                )
                self._db.execute(
                    "INSERT INTO pane_heads VALUES (?,?,?,?,?,?,?) ON CONFLICT(session_id,pane_id) DO UPDATE SET pane=excluded.pane,engine=excluded.engine,model=excluded.model,params=excluded.params,head_id=excluded.head_id",
                    [session_id, pane_id, pane, engine, model, json.dumps(params), mid],
                )
                self._db.execute("COMMIT")
                return mid
            except Exception:
                self._db.execute("ROLLBACK")
                raise

    def append_message(self, sid, pid, parent, body):
        with self._lock:
            mid = body.get("id") or uuid.uuid4().hex
            body = {**body, "id": mid, "parent_id": parent}
            self._db.execute(
                "INSERT INTO graph_messages VALUES (?,?,?,?,?,?)",
                [mid, sid, pid, parent, json.dumps(body), time.time()],
            )
            self._db.execute(
                "UPDATE pane_heads SET head_id=? WHERE session_id=? AND pane_id=? AND head_id IS NOT DISTINCT FROM ?",
                [mid, sid, pid, parent],
            )
            self._db.execute(
                "UPDATE sessions SET updated=? WHERE id=?", [time.time(), sid]
            )
            return mid

    def update_message(self, mid, body):
        rows = self._q("SELECT parent_id,body FROM graph_messages WHERE id=?", [mid])
        if not rows:
            raise ValueError("Unknown message")
        saved = {
            **json.loads(rows[0]["body"]),
            **body,
            "id": mid,
            "parent_id": rows[0]["parent_id"],
        }
        self._q("UPDATE graph_messages SET body=? WHERE id=?", [json.dumps(saved), mid])

    def record_turn(
        self, *, session_id, pane, engine, model, params, user, reasoning, content
    ):
        pid = f"legacy-{pane}"
        mid = self.begin_turn(
            session_id=session_id,
            pane_id=pid,
            pane=pane,
            engine=engine,
            model=model,
            params=params,
            user=user,
        )
        self.append_message(
            session_id,
            pid,
            mid,
            dict(
                role="assistant",
                content=content,
                reasoning=reasoning,
                status="completed",
            ),
        )

    def record_run(self, run):
        with self._lock:
            keys = [
                "id",
                "ts",
                "session_id",
                "group_id",
                "pane",
                "engine",
                "engine_name",
                "model",
                "prompt",
                "params",
                "tools",
                "metrics",
                "error",
                "reasoning",
                "content",
            ]
            vals = [
                (
                    json.dumps(run.get(k) or ([] if k == "tools" else {}))
                    if k in ("params", "tools", "metrics")
                    else run.get(k)
                )
                for k in keys
            ]
            self._db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET metrics=excluded.metrics,error=excluded.error,reasoning=excluded.reasoning,content=excluded.content",
                vals,
            )

    def reserve_run(self, request_id, run_id, sid, pid):
        with self._lock:
            old = self.run_by_request(request_id)
            if old:
                return old
            self._db.execute(
                "INSERT INTO request_runs VALUES (?,?,?,?,?,?)",
                [request_id, run_id, sid, pid, "running", "{}"],
            )
            return None

    def update_run(self, rid, status, body):
        self._q(
            "UPDATE request_runs SET status=?,body=? WHERE id=?",
            [status, json.dumps(body), rid],
        )

    def run_by_request(self, request_id):
        rows = self._q("SELECT * FROM request_runs WHERE request_id=?", [request_id])
        return self._decode_run(rows[0]) if rows else None

    def run(self, rid):
        rows = self._q("SELECT * FROM request_runs WHERE id=?", [rid])
        return self._decode_run(rows[0]) if rows else None

    def _decode_run(self, r):
        body = json.loads(r.pop("body") or "{}")
        return {**r, **body}

    def sessions(self, limit=100, query=""):
        # A Smart Compare without a vote is not listed: opened as a chat, it would show the names.
        return self._q(
            "SELECT s.*, (SELECT coalesce(max(c),0) FROM (SELECT count(*) AS c FROM graph_messages m WHERE m.session_id=s.id AND json_extract_string(m.body,'$.role')='user' GROUP BY m.pane_id)) AS turns,(SELECT string_agg(DISTINCT p.engine, ', ') FROM pane_heads p WHERE p.session_id=s.id) AS engines FROM sessions s WHERE (s.id NOT LIKE 'blind-%' OR EXISTS(SELECT 1 FROM control_records c WHERE c.namespace='blind_compare_votes' AND c.key=s.id)) AND (?='' OR s.title ILIKE ? OR EXISTS(SELECT 1 FROM graph_messages m WHERE m.session_id=s.id AND json_extract_string(m.body,'$.content') ILIKE ?)) ORDER BY s.updated DESC LIMIT ?",
            [query, f"%{query}%", f"%{query}%", max(1, min(limit, 1000))],
        )

    def session(self, sid):
        rows = self._q("SELECT * FROM sessions WHERE id=?", [sid])
        if not rows:
            return None
        panes = self._q(
            "SELECT * FROM pane_heads WHERE session_id=? ORDER BY pane", [sid]
        )
        for p in panes:
            p.pop("session_id")
            p["params"] = json.loads(p["params"] or "{}")
            p["history"] = self.history(sid, p["pane_id"])
            p["artifacts"] = self._q(
                "SELECT id,message_id,src,title,created FROM artifact_revisions WHERE session_id=? AND pane_id=? ORDER BY created",
                [sid, p["pane_id"]],
            )
            p["branches"] = [
                json.loads(r["body"])
                for r in self._q(
                    "SELECT body FROM graph_messages WHERE session_id=? AND pane_id=? ORDER BY created",
                    [sid, p["pane_id"]],
                )
            ]
        return {**rows[0], "panes": panes}

    def add_artifact(self, sid, pid, mid, src, title):
        self._require_pane(sid, pid)
        if not self._q(
            "SELECT id FROM graph_messages WHERE id=? AND session_id=? AND pane_id=?",
            [mid, sid, pid],
        ):
            raise ValueError("Artifact message is not in this pane")
        aid = uuid.uuid4().hex
        self._q(
            "INSERT INTO artifact_revisions VALUES (?,?,?,?,?,?,?)",
            [aid, sid, pid, mid, src, title, time.time()],
        )
        return self._q(
            "SELECT id,message_id,src,title,created FROM artifact_revisions WHERE id=?",
            [aid],
        )[0]

    def reset_pane(self, sid, pid):
        self._require_pane(sid, pid)
        self._q(
            "UPDATE pane_heads SET head_id=NULL WHERE session_id=? AND pane_id=?",
            [sid, pid],
        )

    def set_head(self, sid, pid, mid):
        self._require_pane(sid, pid)
        if mid and not self._q(
            "SELECT id FROM graph_messages WHERE id=? AND session_id=? AND pane_id=?",
            [mid, sid, pid],
        ):
            raise ValueError("No such branch message")
        self._q(
            "UPDATE pane_heads SET head_id=? WHERE session_id=? AND pane_id=?",
            [mid, sid, pid],
        )

    def _require_pane(self, sid, pid):
        if not self._q(
            "SELECT 1 FROM pane_heads WHERE session_id=? AND pane_id=?", [sid, pid]
        ):
            raise ValueError("No such pane")

    def rename_session(self, sid, title):
        if not self.session(sid):
            return False
        self._q(
            "UPDATE sessions SET title=?,updated=? WHERE id=?",
            [title[:200], time.time(), sid],
        )
        return True

    def fork(self, sid, pid, mid):
        p = next(
            (
                p
                for p in (self.session(sid) or {}).get("panes", [])
                if p["pane_id"] == pid
            ),
            None,
        )
        if p is None:
            raise ValueError("No such pane")
        history = self.history(sid, pid, mid)
        mid = history[-1]["id"] if history else None
        selected_ids = {m["id"] for m in history}
        artifacts = [
            a for a in p.get("artifacts", []) if a["message_id"] in selected_ids
        ]
        return self.import_session(
            {
                "version": 1,
                "session": {
                    "title": "Fork: " + self.session(sid)["title"],
                    "panes": [
                        {
                            **p,
                            "history": history,
                            "branches": history,
                            "head_id": mid,
                            "artifacts": artifacts,
                        }
                    ],
                },
            }
        )

    def import_session(self, payload):
        if not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(payload.get("session"), dict):
            raise ValueError("Unsupported conversation export")
        s = payload["session"]
        panes = s.get("panes", [])
        if not isinstance(panes, list) or len(panes) > 16:
            raise ValueError("Invalid panes")
        sid, now = uuid.uuid4().hex, time.time()
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute(
                    "INSERT INTO sessions VALUES (?,?,?,?)",
                    [sid, str(s.get("title", "Imported conversation"))[:200], now, now],
                )
                for idx, p in enumerate(panes):
                    if not isinstance(p, dict):
                        raise ValueError("Invalid pane")
                    validate_params(p.get("params", {}))
                    if not isinstance(p.get("engine", ""), str) or not isinstance(p.get("model", ""), str):
                        raise ValueError("Pane engine and model must be text")
                    artifacts = p.get("artifacts", [])
                    if not isinstance(artifacts, list) or len(artifacts) > 10000:
                        raise ValueError("Invalid artifact collection")
                    pid = uuid.uuid4().hex
                    branches = p.get("branches", p.get("history", []))
                    if not isinstance(branches, list) or len(branches) > 10000:
                        raise ValueError("Invalid message collection")
                    if any(
                        not isinstance(m, dict)
                        or not isinstance(m.get("id", str(i)), str)
                        for i, m in enumerate(branches)
                    ):
                        raise ValueError("Invalid message IDs")
                    for message in branches:
                        validate_import_message(message)
                    ids = {
                        m.get("id", str(i)): uuid.uuid4().hex
                        for i, m in enumerate(branches)
                    }
                    if len(ids) != len(branches):
                        raise ValueError("Message IDs must be unique")
                    parents = {}
                    previous = None
                    for i, m in enumerate(branches):
                        old_id = m.get("id", str(i))
                        parent = m.get("parent_id", previous)
                        if parent is not None and (
                            not isinstance(parent, str) or parent not in ids
                        ):
                            raise ValueError("Invalid imported parent")
                        parents[old_id] = parent
                        previous = old_id
                    visited = set()
                    for old_id in parents:
                        trail = set()
                        cursor = old_id
                        while cursor is not None and cursor not in visited:
                            if cursor in trail:
                                raise ValueError("Cyclic conversation graph")
                            trail.add(cursor)
                            cursor = parents[cursor]
                        visited.update(trail)
                    selected = p.get("head_id", previous)
                    if selected is not None and selected not in ids:
                        raise ValueError("Invalid active branch")
                    previous = None
                    for i, m in enumerate(branches):
                        if m.get("role") not in (
                            "user",
                            "assistant",
                            "tool",
                            "system",
                        ) or not isinstance(m.get("content", ""), (str, type(None))):
                            raise ValueError("Invalid message")
                        old_id = m.get("id", str(i))
                        parent = m.get("parent_id", previous)
                        if parent is not None and parent not in ids:
                            raise ValueError("Invalid imported parent")
                        body = {
                            k: m[k]
                            for k in (
                                "role",
                                "content",
                                "reasoning",
                                "tool_calls",
                                "tool_call_id",
                                "status",
                                "attachments",
                            )
                            if k in m
                        }
                        body.update(id=ids[old_id], parent_id=ids.get(parent))
                        self._db.execute(
                            "INSERT INTO graph_messages VALUES (?,?,?,?,?,?)",
                            [
                                body["id"],
                                sid,
                                pid,
                                body["parent_id"],
                                json.dumps(body),
                                now + i / 1000,
                            ],
                        )
                        previous = old_id
                    head = ids.get(p.get("head_id", previous))
                    self._db.execute(
                        "INSERT INTO pane_heads VALUES (?,?,?,?,?,?,?)",
                        [
                            sid,
                            pid,
                            idx,
                            str(p.get("engine", "")),
                            str(p.get("model", "")),
                            json.dumps(p.get("params", {})),
                            head,
                        ],
                    )
                    for artifact in artifacts:
                        if (
                            not isinstance(artifact, dict)
                            or not isinstance(artifact.get("message_id"), str)
                            or artifact.get("message_id") not in ids
                            or not isinstance(artifact.get("src"), str)
                            or len(artifact["src"]) > 2_000_000
                        ):
                            raise ValueError("Invalid artifact revision")
                        self.add_artifact(
                            sid,
                            pid,
                            ids[artifact["message_id"]],
                            artifact["src"],
                            str(artifact.get("title", "Artifact"))[:200],
                        )
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
        return self.session(sid)

    def delete_session(self, sid):
        with self._lock:
            found = bool(self._q("SELECT 1 FROM sessions WHERE id=?", [sid]))
            self._db.execute("BEGIN")
            try:
                for table in (
                    "artifact_revisions", "graph_messages", "pane_heads",
                    "messages", "panes", "runs", "request_runs",
                ):
                    self._db.execute(f"DELETE FROM {table} WHERE session_id=?", [sid])
                self._db.execute("DELETE FROM sessions WHERE id=?", [sid])
                self._db.execute("COMMIT")
            except Exception:
                self._db.execute("ROLLBACK")
                raise
            return found

    def runs(self, limit=200):
        rows = self._q(
            "SELECT r.*, q.status, q.pane_id, q.request_id FROM runs r LEFT JOIN request_runs q ON q.id=r.id ORDER BY ts DESC LIMIT ?",
            [max(1, min(limit, 1000))],
        )
        for r in rows:
            for k in ("params", "tools", "metrics"):
                r[k] = json.loads(r[k] or "null")
            r["status"] = r["status"] or ("failed" if r.get("error") else "completed")
            r["group"] = r.pop("group_id")
        return rows
