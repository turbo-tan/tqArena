"""Durable provider and client-session records through ConversationStore."""

import json
import time

CONTROL_SCHEMA = [
    "CREATE TABLE IF NOT EXISTS control_records(namespace TEXT,key TEXT,body JSON,updated DOUBLE,PRIMARY KEY(namespace,key))",
    "CREATE TABLE IF NOT EXISTS control_events(owner TEXT,seq BIGINT,body JSON,created DOUBLE,PRIMARY KEY(owner,seq))",
]


class ControlStore:
    def control_get(self, namespace, key):
        rows = self._q(
            "SELECT body FROM control_records WHERE namespace=? AND key=?",
            [namespace, key],
        )
        return json.loads(rows[0]["body"]) if rows else None

    def control_put(self, namespace, key, body):
        self._q(
            "INSERT INTO control_records VALUES (?,?,?,?) ON CONFLICT(namespace,key) DO UPDATE SET body=excluded.body,updated=excluded.updated",
            [namespace, key, json.dumps(body, allow_nan=False), time.time()],
        )

    def control_update(self, namespace, key, **changes):
        """Changes some fields of a record as it is now, not as somebody read it earlier. Returns the record, or None."""
        with self._lock:
            body = self.control_get(namespace, key)
            if body is not None:
                body.update(changes)
                self.control_put(namespace, key, body)
            return body

    def control_put_if_absent(self, namespace, key, body):
        return bool(self._q(
            "INSERT INTO control_records VALUES (?,?,?,?) ON CONFLICT(namespace,key) DO NOTHING RETURNING key",
            [namespace, key, json.dumps(body, allow_nan=False), time.time()],
        ))

    def control_list(self, namespace, limit=1000):
        return [
            json.loads(r["body"])
            for r in self._q(
                "SELECT body FROM control_records WHERE namespace=? ORDER BY updated DESC LIMIT ?",
                [namespace, min(limit, 10000)],
            )
        ]

    def control_delete(self, namespace, key):
        self._q(
            "DELETE FROM control_records WHERE namespace=? AND key=?", [namespace, key]
        )

    def control_event(self, owner, body):
        with self._lock:
            seq = self._db.execute(
                "SELECT coalesce(max(seq),0)+1 FROM control_events WHERE owner=?",
                [owner],
            ).fetchone()[0]
            self._db.execute(
                "INSERT INTO control_events VALUES (?,?,?,?)",
                [owner, seq, json.dumps(body, allow_nan=False), time.time()],
            )
            return seq

    def control_events(self, owner, after=0, limit=200):
        # The number of the row goes last: a body can carry a "seq" of its own (a mention has the one of its Room message).
        return [
            {**json.loads(r["body"]), "seq": r["seq"]}
            for r in self._q(
                "SELECT seq,body FROM control_events WHERE owner=? AND seq>? ORDER BY seq LIMIT ?",
                [owner, after, min(limit, 1000)],
            )
        ]
