"""Notebooks and their cells (code, outputs, per-cell chat), used through ConversationStore."""
import json
import time
import uuid

NOTEBOOK_SCHEMA = [
    "CREATE TABLE IF NOT EXISTS notebooks(id TEXT PRIMARY KEY,name TEXT,engine_id TEXT,created DOUBLE,updated DOUBLE)",
    "CREATE TABLE IF NOT EXISTS notebook_cells(id TEXT PRIMARY KEY,notebook_id TEXT,position INTEGER,kind TEXT,source TEXT,"
    "outputs TEXT,execution_count INTEGER,status TEXT,chat TEXT,updated DOUBLE)",
]

CELL_KINDS = ("code", "markdown")
CELL_FIELDS = "id,notebook_id,position,kind,source,outputs,execution_count,status,chat,updated"


def _cell(row):
    row["outputs"] = json.loads(row["outputs"]) if row["outputs"] else []
    row["chat"] = json.loads(row["chat"]) if row["chat"] else []
    return row


class NotebookStore:
    def notebooks(self):
        return self._q(
            "SELECT n.*,(SELECT count(*) FROM notebook_cells c WHERE c.notebook_id=n.id) AS cells "
            "FROM notebooks n ORDER BY updated DESC"
        )

    def notebook(self, nid):
        rows = self._q("SELECT * FROM notebooks WHERE id=?", [nid])
        if not rows:
            return None
        nb = rows[0]
        nb["cells"] = self.notebook_cells(nid)
        return nb

    def notebook_cells(self, nid):
        return [_cell(r) for r in self._q(
            f"SELECT {CELL_FIELDS} FROM notebook_cells WHERE notebook_id=? ORDER BY position", [nid])]

    def notebook_cell(self, nid, cid):
        rows = self._q(f"SELECT {CELL_FIELDS} FROM notebook_cells WHERE notebook_id=? AND id=?", [nid, cid])
        return _cell(rows[0]) if rows else None

    def create_notebook(self, name, engine_id=None, cells=()):
        """New notebook with optional cells [{kind, source, outputs?, chat?, execution_count?}] in order."""
        nid, now = uuid.uuid4().hex, time.time()
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute("INSERT INTO notebooks VALUES (?,?,?,?,?)", [nid, name, engine_id, now, now])
                for i, c in enumerate(cells):
                    self._insert_cell(nid, i, c, now)
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return nid

    def _insert_cell(self, nid, position, c, now):
        cid = c.get("id") or uuid.uuid4().hex
        self._db.execute(
            "INSERT INTO notebook_cells VALUES (?,?,?,?,?,?,?,?,?,?)",
            [cid, nid, position, c.get("kind", "code"), c.get("source", ""), json.dumps(c.get("outputs") or []),
             c.get("execution_count"), c.get("status") or "idle", json.dumps(c.get("chat") or []), now],
        )
        return cid

    def update_notebook(self, nid, **fields):
        allowed = {k: v for k, v in fields.items() if k in ("name", "engine_id")}
        sets = "".join(f"{k}=?," for k in allowed)
        self._q(f"UPDATE notebooks SET {sets}updated=? WHERE id=?", [*allowed.values(), time.time(), nid])

    def delete_notebook(self, nid):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute("DELETE FROM notebook_cells WHERE notebook_id=?", [nid])
                found = self._db.execute("DELETE FROM notebooks WHERE id=? RETURNING id", [nid]).fetchone()
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return bool(found)

    def add_notebook_cell(self, nid, cell, index=None):
        """Insert a cell at index (default: end); later cells move down one place."""
        now = time.time()
        with self._lock:
            self._db.execute("BEGIN")
            try:
                count = self._db.execute("SELECT count(*) FROM notebook_cells WHERE notebook_id=?", [nid]).fetchone()[0]
                index = count if index is None else max(0, min(int(index), count))
                self._db.execute("UPDATE notebook_cells SET position=position+1 WHERE notebook_id=? AND position>=?", [nid, index])
                cid = self._insert_cell(nid, index, cell, now)
                self._db.execute("UPDATE notebooks SET updated=? WHERE id=?", [now, nid])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return cid

    def update_notebook_cell(self, nid, cid, **fields):
        values = {}
        for k, v in fields.items():
            if k in ("source", "kind", "status", "execution_count"):
                values[k] = v
            elif k in ("outputs", "chat"):
                values[k] = json.dumps(v)
        if not values:
            return
        now = time.time()
        sets = "".join(f"{k}=?," for k in values)
        with self._lock:
            self._db.execute(f"UPDATE notebook_cells SET {sets}updated=? WHERE notebook_id=? AND id=?", [*values.values(), now, nid, cid])
            self._db.execute("UPDATE notebooks SET updated=? WHERE id=?", [now, nid])

    def delete_notebook_cell(self, nid, cid):
        with self._lock:
            row = self._db.execute("SELECT position FROM notebook_cells WHERE notebook_id=? AND id=?", [nid, cid]).fetchone()
            if not row:
                return False
            self._db.execute("DELETE FROM notebook_cells WHERE notebook_id=? AND id=?", [nid, cid])
            self._db.execute("UPDATE notebook_cells SET position=position-1 WHERE notebook_id=? AND position>?", [nid, row[0]])
            self._db.execute("UPDATE notebooks SET updated=? WHERE id=?", [time.time(), nid])
        return True

    def move_notebook_cell(self, nid, cid, index):
        """Move a cell to index; the others keep their relative order."""
        with self._lock:
            ids = [r[0] for r in self._db.execute(
                "SELECT id FROM notebook_cells WHERE notebook_id=? ORDER BY position", [nid]).fetchall()]
            if cid not in ids:
                return False
            ids.remove(cid)
            ids.insert(max(0, min(int(index), len(ids))), cid)
            self._db.executemany("UPDATE notebook_cells SET position=? WHERE id=?", [[i, c] for i, c in enumerate(ids)])
        return True
