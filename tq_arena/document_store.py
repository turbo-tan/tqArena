"""Uploaded documents, their passages and embedding vectors, used through ConversationStore."""
import json
import time

DOCUMENT_SCHEMA = [
    "CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,name TEXT,kind TEXT,size BIGINT,sha256 TEXT,pages INTEGER,characters BIGINT,file TEXT,created DOUBLE)",
    "CREATE TABLE IF NOT EXISTS document_passages(document_id TEXT,idx INTEGER,page INTEGER,start_offset BIGINT,end_offset BIGINT,text TEXT,"
    "category TEXT,confidence DOUBLE,category_engine TEXT,category_model TEXT,PRIMARY KEY(document_id,idx))",
    "CREATE TABLE IF NOT EXISTS document_vectors(document_id TEXT,engine_id TEXT,model TEXT,dims INTEGER,count INTEGER,vectors BLOB,created DOUBLE,"
    "PRIMARY KEY(document_id,engine_id,model))",
    "ALTER TABLE document_passages ADD COLUMN IF NOT EXISTS fields TEXT",
]

PASSAGE_FIELDS = "idx,page,start_offset,end_offset,text,category,confidence,category_engine,category_model,fields"


class DocumentStore:
    def create_document(self, doc, passages):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute(
                    "INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?)",
                    [doc["id"], doc["name"], doc["kind"], doc["size"], doc["sha256"], doc["pages"],
                     doc["characters"], doc["file"], doc.get("created", time.time())],
                )
                self._db.executemany(
                    "INSERT INTO document_passages(document_id,idx,page,start_offset,end_offset,text) VALUES (?,?,?,?,?,?)",
                    [[doc["id"], i, p["page"], p["start"], p["end"], p["text"]] for i, p in enumerate(passages)],
                )
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise

    def documents(self):
        return self._q(
            "SELECT d.*,(SELECT count(*) FROM document_passages p WHERE p.document_id=d.id) AS passages,"
            "(SELECT count(*) FROM document_passages p WHERE p.document_id=d.id AND p.category IS NOT NULL) AS categorised "
            "FROM documents d ORDER BY created DESC"
        )

    def document(self, did):
        rows = self._q("SELECT * FROM documents WHERE id=?", [did])
        if not rows:
            return None
        doc = rows[0]
        doc["passages"] = self.document_passages(did)
        doc["embeddings"] = self._q(
            "SELECT engine_id,model,dims,count,created FROM document_vectors WHERE document_id=? ORDER BY created",
            [did],
        )
        return doc

    def document_passages(self, did):
        rows = self._q(f"SELECT {PASSAGE_FIELDS} FROM document_passages WHERE document_id=? ORDER BY idx", [did])
        for row in rows:
            row["index"] = row.pop("idx")
            row["start"] = row.pop("start_offset")
            row["end"] = row.pop("end_offset")
            row["fields"] = json.loads(row["fields"]) if row["fields"] else None
        return rows

    def delete_document(self, did):
        with self._lock:
            self._db.execute("BEGIN")
            try:
                found = self._db.execute("SELECT file FROM documents WHERE id=?", [did]).fetchone()
                for table, key in (("document_vectors", "document_id"), ("document_passages", "document_id"), ("documents", "id")):
                    self._db.execute(f"DELETE FROM {table} WHERE {key}=?", [did])
                self._db.execute("COMMIT")
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return found[0] if found else None

    def put_document_vectors(self, did, engine_id, model, dims, count, blob):
        self._q(
            "INSERT INTO document_vectors VALUES (?,?,?,?,?,?,?) ON CONFLICT(document_id,engine_id,model) "
            "DO UPDATE SET dims=excluded.dims,count=excluded.count,vectors=excluded.vectors,created=excluded.created",
            [did, engine_id, model, dims, count, blob, time.time()],
        )

    def document_vectors(self, did, engine_id):
        """Latest stored vectors of a document for one engine, any model."""
        rows = self._q(
            "SELECT model,dims,count,vectors FROM document_vectors WHERE document_id=? AND engine_id=? ORDER BY created DESC LIMIT 1",
            [did, engine_id],
        )
        return rows[0] if rows else None

    def set_passage_categories(self, did, rows):
        with self._lock:
            self._db.executemany(
                "UPDATE document_passages SET category=?,confidence=?,category_engine=?,category_model=?,fields=? WHERE document_id=? AND idx=?",
                [[r["category"], r.get("confidence"), r["engine"], r["model"],
                  json.dumps(r["fields"]) if r.get("fields") else None, did, r["index"]] for r in rows],
            )
