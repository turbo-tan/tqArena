"""Durable discussion-room storage, used through ConversationStore."""
import json
import time
import uuid

ROOM_SCHEMA = [
    "CREATE TABLE IF NOT EXISTS rooms(id TEXT PRIMARY KEY, session_id TEXT, settings JSON, summary TEXT, created DOUBLE, updated DOUBLE)",
    "CREATE TABLE IF NOT EXISTS room_participants(room_id TEXT, slug TEXT, profile_id TEXT, role TEXT, card JSON, muted BOOLEAN, pinned BOOLEAN, budget JSON, PRIMARY KEY(room_id,slug))",
    "CREATE TABLE IF NOT EXISTS room_messages(id TEXT PRIMARY KEY,room_id TEXT,seq INTEGER,author TEXT,kind TEXT,content TEXT,reasoning TEXT,mentions JSON,reply_to TEXT,run_id TEXT,created DOUBLE,attachments JSON DEFAULT '[]',UNIQUE(room_id,seq))",
    "CREATE TABLE IF NOT EXISTS room_cursors(room_id TEXT,slug TEXT,last_seq INTEGER,PRIMARY KEY(room_id,slug))",
    "CREATE TABLE IF NOT EXISTS room_decisions(id TEXT PRIMARY KEY,room_id TEXT,after_seq INTEGER,stage TEXT,body JSON,ms DOUBLE,created DOUBLE)",
]


def decoded(row, fields):
    return {k: json.loads(v) if k in fields and isinstance(v, str) else v for k, v in row.items()}


class RoomStore:
    def start_room_run(self, rid, author, run_id, reply_to, kind="model"):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self.reserve_run(run_id, run_id, rid, "room:" + author)
                message = self.append_room_message(
                    rid, author, kind, "", reply_to=reply_to, run_id=run_id
                )
                self._db.execute("COMMIT")
                return message
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def checkpoint_room_run(self, run_id, content, reasoning):
        self._q(
            "UPDATE room_messages SET content=?,reasoning=? WHERE run_id=? "
            "AND EXISTS(SELECT 1 FROM request_runs WHERE id=? AND status='running')",
            [content, reasoning, run_id, run_id],
        )

    def finish_room_run(self, rid, run, status, kind, stored, mentions):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute(
                    "UPDATE room_messages SET kind=?,content=?,reasoning=?,mentions=? WHERE run_id=?",
                    [kind, stored, run["reasoning"], json.dumps(mentions), run["id"]],
                )
                row = self._q("SELECT * FROM room_messages WHERE run_id=?", [run["id"]])[0]
                self.record_run(run)
                self.update_run(run["id"], status, {"room_id": rid, "room_message_id": row["id"]})
                self.set_room_cursor(rid, row["author"], row["seq"])
                if kind == "folded":
                    self.room_decision(rid, row["seq"], "echo", {"action": "fold", "content": run["content"]})
                self._db.execute("UPDATE rooms SET updated=? WHERE id=?", [time.time(), rid])
                self._db.execute("COMMIT")
                return decoded(row, {"mentions", "attachments"}) | {"status": status, "metrics": run["metrics"], "error": run["error"]}
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def create_room(self, settings, session_id=None, clone_participants_from=None):
        rid, now = uuid.uuid4().hex, time.time()
        with self._lock:
            self._db.execute("BEGIN")
            try:
                if clone_participants_from is not None and not self._q("SELECT 1 FROM rooms WHERE id=?", [clone_participants_from]):
                    raise ValueError("Room to copy participants from was not found")
                self._db.execute("INSERT INTO rooms VALUES (?,?,?,?,?,?)", [rid, session_id, json.dumps(settings), "", now, now])
                if clone_participants_from is not None:
                    self._db.execute(
                        "INSERT INTO room_participants SELECT ?,slug,profile_id,role,card,muted,pinned,budget FROM room_participants WHERE room_id=?",
                        [rid, clone_participants_from],
                    )
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return self.room(rid)

    def delete_room(self, rid):
        with self._lock:
            if not self._q("SELECT 1 FROM rooms WHERE id=?", [rid]):
                return False
            self._db.execute("BEGIN")
            try:
                for table in ("runs", "request_runs"):
                    self._db.execute(
                        f"DELETE FROM {table} WHERE id IN "
                        "(SELECT run_id FROM room_messages WHERE room_id=?) OR session_id=?",
                        [rid, rid],
                    )
                for table in ("room_participants", "room_cursors", "room_decisions", "room_messages"):
                    self._db.execute(f"DELETE FROM {table} WHERE room_id=?", [rid])
                self._db.execute("DELETE FROM rooms WHERE id=?", [rid])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            return True

    def clear_room(self, rid):
        """Remove messages, decisions, and cursors for a room while keeping participants and settings."""
        now = time.time()
        with self._lock:
            if not self._q("SELECT 1 FROM rooms WHERE id=?", [rid]):
                return False
            self._db.execute("BEGIN")
            try:
                self._db.execute("DELETE FROM room_decisions WHERE room_id=?", [rid])
                self._db.execute("DELETE FROM room_messages WHERE room_id=?", [rid])
                self._db.execute("UPDATE room_cursors SET last_seq=0 WHERE room_id=?", [rid])
                self._db.execute("UPDATE rooms SET updated=? WHERE id=?", [now, rid])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            return True

    def rooms(self):
        with self._lock:
            out = []
            for row in self._q("SELECT * FROM rooms ORDER BY coalesce(settings->>'pinned','false')='true' DESC, updated DESC LIMIT 100"):
                r = decoded(row, {"settings"})
                r["participants"] = [
                    decoded(p, {"card", "budget"})
                    for p in self._q(
                        "SELECT * FROM room_participants WHERE room_id=? ORDER BY rowid",
                        [r["id"]],
                    )
                ]
                title = (r.get("summary") or "").strip()
                if not title and r.get("session_id"):
                    srows = self._q(
                        "SELECT title FROM sessions WHERE id=?", [r["session_id"]]
                    )
                    if srows:
                        title = (srows[0].get("title") or "").strip()
                if not title:
                    mrows = self._q(
                        "SELECT content FROM room_messages WHERE room_id=? AND kind='human' ORDER BY seq LIMIT 1",
                        [r["id"]],
                    )
                    if mrows:
                        title = " ".join((mrows[0].get("content") or "").split())[:60]
                r["title"] = title
                out.append(r)
            return out

    def conversation_rows(self):
        """Every Room with its name, its people and its last message, without the messages: for the list to switch in."""
        with self._lock:
            people = {}
            for p in self._q("SELECT room_id,slug FROM room_participants ORDER BY rowid"):
                people.setdefault(p["room_id"], []).append(p["slug"])
            rows = self._q(
                "SELECT r.id,r.summary,r.session_id,r.created,r.updated,coalesce(r.settings->>'pinned','false')='true' AS pinned,s.title AS chat,"
                "m.* EXCLUDE(room_id) FROM rooms r LEFT JOIN sessions s ON s.id=r.session_id LEFT JOIN (SELECT room_id,max(seq) AS last_seq,"
                "max(seq) FILTER(kind<>'human') AS news_seq,max(created) AS last_at,arg_max(author,seq) AS last_author,"
                "arg_max(left(content,160),seq) AS last_text,arg_min(left(content,160),seq) FILTER(kind='human') AS question "
                "FROM room_messages WHERE content<>'' GROUP BY room_id) m ON m.room_id=r.id")
        out = []
        for r in rows:
            question, chat, summary = r.pop("question"), r.pop("chat"), r.pop("summary")
            title = (summary or "").strip() or (chat or "").strip() or " ".join((question or "").split())[:60]
            out.append(r | {"title": title, "participants": people.get(r["id"], []), "last_seq": r["last_seq"] or 0, "news_seq": r["news_seq"] or 0})
        return out

    def room_by_session(self, session_id):
        if not session_id:
            return None
        rows = self._q(
            "SELECT id FROM rooms WHERE session_id=? ORDER BY updated DESC LIMIT 1",
            [session_id],
        )
        return rows[0]["id"] if rows else None

    def update_room_summary(self, rid, summary):
        self._q(
            "UPDATE rooms SET summary=?, updated=? WHERE id=?",
            [summary, time.time(), rid],
        )

    def replace_room_participants(self, rid, participants):
        now = time.time()
        slugs = [p["slug"] for p in participants]
        with self._lock:
            self._db.execute("BEGIN")
            try:
                if slugs:
                    placeholders = ",".join("?" for _ in slugs)
                    self._db.execute(
                        f"DELETE FROM room_participants WHERE room_id=? AND slug NOT IN ({placeholders})",
                        [rid, *slugs],
                    )
                else:
                    self._db.execute(
                        "DELETE FROM room_participants WHERE room_id=?", [rid]
                    )
                for p in participants:
                    self._db.execute(
                        "INSERT INTO room_participants VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(room_id,slug) DO UPDATE SET profile_id=excluded.profile_id,role=excluded.role,card=excluded.card,muted=excluded.muted,pinned=excluded.pinned,budget=excluded.budget",
                        [
                            rid,
                            p["slug"],
                            p["profile_id"],
                            p["role"],
                            json.dumps(p["card"]),
                            p["muted"],
                            p["pinned"],
                            json.dumps(p["budget"]),
                        ],
                    )
                self._db.execute("UPDATE rooms SET updated=? WHERE id=?", [now, rid])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def room(self, rid):
        with self._lock:
            rows = self._q("SELECT * FROM rooms WHERE id=?", [rid])
            if not rows:
                return None
            r = decoded(rows[0], {"settings"})
            r["participants"] = [decoded(p, {"card", "budget"}) for p in self._q("SELECT * FROM room_participants WHERE room_id=? ORDER BY slug", [rid])]
            r["messages"] = [decoded(m, {"mentions", "attachments", "metrics"}) for m in self._q("SELECT m.*, r.metrics, r.error, rr.status FROM room_messages m LEFT JOIN runs r ON r.id=m.run_id LEFT JOIN request_runs rr ON rr.id=m.run_id WHERE m.room_id=? ORDER BY m.seq", [rid])]
            return r

    def update_room_settings(self, rid, settings):
        self._q("UPDATE rooms SET settings=?,updated=? WHERE id=?", [json.dumps(settings), time.time(), rid])

    def pin_room(self, rid, pinned):
        """Pinned Rooms come first in the list. Works while the Room is answering and does not count as activity."""
        with self._lock:
            rows = self._q("SELECT settings FROM rooms WHERE id=?", [rid])
            if rows:
                self._q("UPDATE rooms SET settings=? WHERE id=?", [json.dumps(json.loads(rows[0]["settings"] or "{}") | {"pinned": pinned}), rid])
            return bool(rows)

    def put_room_participant(self, rid, p):
        with self._lock:
            self._db.execute("INSERT INTO room_participants VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(room_id,slug) DO UPDATE SET profile_id=excluded.profile_id,role=excluded.role,card=excluded.card,muted=excluded.muted,pinned=excluded.pinned,budget=excluded.budget", [rid, p["slug"], p["profile_id"], p["role"], json.dumps(p["card"]), p["muted"], p["pinned"], json.dumps(p["budget"])])

    def update_room_participant(self, rid, old_slug, p):
        with self._lock:
            now = time.time()
            self._db.execute("BEGIN")
            try:
                self._db.execute(
                    "UPDATE room_participants SET slug=?,profile_id=?,role=?,card=?,muted=?,pinned=?,budget=? WHERE room_id=? AND slug=?",
                    [p["slug"], p["profile_id"], p["role"], json.dumps(p["card"]), p["muted"], p["pinned"], json.dumps(p["budget"]), rid, old_slug],
                )
                if old_slug != p["slug"]:
                    self._db.execute("DELETE FROM room_cursors WHERE room_id=? AND slug=?", [rid, p["slug"]])
                    self._db.execute("UPDATE room_cursors SET slug=? WHERE room_id=? AND slug=?", [p["slug"], rid, old_slug])
                self._db.execute("UPDATE rooms SET updated=? WHERE id=?", [now, rid])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def delete_room_participant(self, rid, slug):
        with self._lock:
            now = time.time()
            self._db.execute("BEGIN")
            try:
                self._db.execute("DELETE FROM room_cursors WHERE room_id=? AND slug=?", [rid, slug])
                self._db.execute("DELETE FROM room_participants WHERE room_id=? AND slug=?", [rid, slug])
                self._db.execute("UPDATE rooms SET updated=? WHERE id=?", [now, rid])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def append_room_message(self, rid, author, kind, content, reasoning="", mentions=None, reply_to=None, run_id=None, attachments=None):
        with self._lock:
            seq = self._db.execute("SELECT coalesce(max(seq),0)+1 FROM room_messages WHERE room_id=?", [rid]).fetchone()[0]
            mid, now = uuid.uuid4().hex, time.time()
            self._db.execute(
                "INSERT INTO room_messages (id,room_id,seq,author,kind,content,reasoning,mentions,reply_to,run_id,created,attachments) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                [mid, rid, seq, author, kind, content, reasoning, json.dumps(mentions or []), reply_to, run_id, now, json.dumps(attachments or [])],
            )
            self._db.execute("UPDATE rooms SET updated=? WHERE id=?", [now, rid])
            return decoded(self._q("SELECT * FROM room_messages WHERE id=?", [mid])[0], {"mentions", "attachments"})

    def room_decision(self, rid, after_seq, stage, body, ms=0):
        self._q("INSERT INTO room_decisions VALUES (?,?,?,?,?,?,?)", [uuid.uuid4().hex, rid, after_seq, stage, json.dumps(body), ms, time.time()])

    def room_decisions(self, rid):
        return [decoded(r, {"body"}) for r in self._q("SELECT * FROM room_decisions WHERE room_id=? ORDER BY created,id", [rid])]

    def set_room_cursor(self, rid, slug, seq):
        self._q("INSERT INTO room_cursors VALUES (?,?,?) ON CONFLICT(room_id,slug) DO UPDATE SET last_seq=excluded.last_seq", [rid, slug, seq])
