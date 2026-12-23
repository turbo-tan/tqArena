"""Task bookings share the Ops lock and claim ledger."""
import time
import uuid
from math import isfinite

BOOKING_FIELDS = ("id", "task_id", "machine", "resource", "starts", "ends", "state", "node_id",
                  "claim_id", "lease_until", "result", "series_id")
LEASE_SECONDS = 20


class BookingStore:
    def ops_task_booked(self, task_id):
        return bool(self._x("SELECT 1 FROM ops_bookings WHERE task_id = ? AND ends > ? "
                            "AND state IN ('booked','running')", [task_id, time.time()]))

    def ops_task_claim_active(self, task_id, now=None):
        return bool(self._x("SELECT 1 FROM ops_bookings b JOIN ops_claims c ON b.claim_id = c.id "
                            "WHERE b.task_id = ? AND c.released IS NULL AND c.expires > ?",
                            [task_id, time.time() if now is None else now]))

    def ops_booked_claim(self, cid):
        return bool(self._x("SELECT 1 FROM ops_bookings WHERE claim_id = ?", [int(cid)]))

    def ops_booking_overlap(self, machine, resource, starts, ends, exclude=None):
        rows = self._x(
            "SELECT id FROM ops_bookings WHERE machine = ? AND resource = ? AND starts < ? AND ends > ? "
            "AND state IN ('booked', 'running') AND id != ? LIMIT 1",
            [machine, resource, ends, starts, exclude or ""],
        )
        return bool(rows)

    def ops_bookings(self, task_id=None, now=None):
        now = time.time() if now is None else now
        sql = "SELECT " + ", ".join(BOOKING_FIELDS) + " FROM ops_bookings"
        if task_id:
            rows = self._x(sql + " WHERE task_id = ? ORDER BY "
                           "CASE WHEN ends > ? AND state IN ('booked', 'running') THEN starts END ASC NULLS LAST,"
                           " starts DESC LIMIT 48", [task_id, now])
        else:
            rows = self._x(sql + " WHERE ends > ? AND state IN ('booked', 'running') ORDER BY starts LIMIT 500", [now])
        return self._booking_rows(rows, now)

    @staticmethod
    def _booking_rows(rows, now):
        results = []
        for row in rows:
            record = dict(zip(BOOKING_FIELDS, row))
            if record["state"] in ("booked", "running") and record["ends"] <= now:
                record["state"] = "expired"
            elif record["state"] == "running" and record["lease_until"] <= now:
                record["state"] = "lease lost"
            results.append(record)
        return results

    def ops_calendar(self, starts, ends, now):
        fields = ", ".join(BOOKING_FIELDS)
        with self._lock:
            rows = self._x(f"SELECT {fields} FROM ops_bookings WHERE starts < ? AND ends > ? ORDER BY starts",
                           [ends, starts])
            claims = self._x(
                "SELECT c.id,c.machine,c.resource,c.holder,c.task,c.claimed,"
                " least(c.expires,coalesce(c.released,c.expires)) FROM ops_claims c"
                " WHERE c.claimed < ? AND least(c.expires,coalesce(c.released,c.expires)) > ?"
                " AND NOT EXISTS (SELECT 1 FROM ops_bookings b WHERE b.claim_id = c.id) ORDER BY c.claimed",
                [ends, starts],
            )
            return self._booking_rows(rows, now), [
                dict(zip(("id", "machine", "resource", "holder", "title", "starts", "ends"), row))
                for row in claims
            ]

    def ops_book(self, task_id, machine, resource, starts, ends, now, later=()):
        windows = [(starts, ends), *later]
        with self._lock:
            if not self._known(machine) or resource not in ("cpu", "gpu"):
                return 400, {"detail": "Choose a configured machine and CPU or GPU"}
            if self._x("SELECT 1 FROM ops_bookings WHERE task_id = ? AND ends > ? AND state IN ('booked','running')",
                       [task_id, now]) or self.ops_task_claim_active(task_id, now):
                return 409, {"detail": "Cancel this task's existing booking first"}
            for index, (start, end) in enumerate(windows):
                prefix = f"Occurrence {index + 1}: " if later else ""
                if not (isfinite(start) and isfinite(end) and now - 5 <= start < end < 253402300800
                        and 60 <= end - start <= 72 * 3600):
                    return 422, {"detail": prefix + "Choose a future window between 1 minute and 72 hours"}
                if index and start < windows[index - 1][1]:
                    return 422, {"detail": prefix + "This repeat overlaps the previous occurrence"}
                if self.ops_booking_overlap(machine, resource, start, end):
                    return 409, {"detail": prefix + "Another booking overlaps this window"}
                if self._x("SELECT 1 FROM ops_claims WHERE machine = ? AND resource = ? AND released IS NULL "
                           "AND claimed < ? AND expires > ?", [machine, resource, end, start]):
                    return 409, {"detail": prefix + "An existing machine claim overlaps this window"}
            ids = [uuid.uuid4().hex for _ in windows]
            series = uuid.uuid4().hex if later else None
            self._x("BEGIN")
            try:
                for bid, (start, end) in zip(ids, windows):
                    self._x("INSERT INTO ops_bookings (id,task_id,machine,resource,starts,ends,state,series_id)"
                            " VALUES (?,?,?,?,?,?,'booked',?)", [bid, task_id, machine, resource, start, end, series])
                self._x("COMMIT")
            except BaseException:
                self._x("ROLLBACK")
                raise
        return 201, {"id": ids[0], "count": len(ids), "series_id": series} if series else {"id": ids[0]}

    def ops_cancel_booking(self, task_id, bid, following=False):
        with self._lock:
            if following:
                rows = self._x("SELECT series_id,starts FROM ops_bookings WHERE id = ? AND task_id = ? AND ends > ?",
                               [bid, task_id, time.time()])
                if not rows or not rows[0][0]:
                    return 0
                where, values = "series_id = ? AND starts >= ?", list(rows[0])
            else:
                where, values = "id = ?", [bid]
            updated = self._x(f"UPDATE ops_bookings SET state = 'cancelled' WHERE {where} AND task_id = ? "
                              "AND state IN ('booked','running') RETURNING id", [*values, task_id])
            return len(updated)

    def ops_node_lease(self, node, job_id, result, eligible, now):
        """Issue exactly one run for a booking, with short renewals tied to this node."""
        with self._lock:
            if job_id:
                return self._continue_node_lease(node, job_id, result, eligible, now)
            if self._x("SELECT 1 FROM ops_bookings WHERE node_id = ? AND state = 'running' AND lease_until > ?",
                       [node["id"], now]):
                return None
            rows = self._x(
                "SELECT id, task_id, ends FROM ops_bookings WHERE machine = ? AND resource = ? AND state = 'booked' "
                "AND starts <= ? AND ends > ? ORDER BY starts", [node["machine"], node["resource"], now, now + 5],
            )
            for bid, task_id, ends in rows:
                if not eligible(task_id):
                    continue
                deadline = min(ends, now + LEASE_SECONDS)
                self._x("BEGIN")
                try:
                    code, claim = self.ops_claim(node["machine"], node["resource"], "node-" + node["id"],
                                                 "tqArena task " + task_id, now=now,
                                                 _booking=bid, _expires=deadline)
                    if code != 200:
                        self._x("ROLLBACK")
                        return None
                    self._x("UPDATE ops_bookings SET state = 'running', node_id = ?, claim_id = ?, lease_until = ? "
                            "WHERE id = ?", [node["id"], claim["id"], deadline, bid])
                    self._x("COMMIT")
                except BaseException:
                    self._x("ROLLBACK")
                    raise
                return self._node_job(bid, task_id, claim["id"], deadline, now)
        return None

    def _continue_node_lease(self, node, job_id, result, eligible, now):
        rows = self._x(
            "SELECT task_id, ends, state, claim_id, lease_until FROM ops_bookings WHERE id = ? AND node_id = ?",
            [job_id, node["id"]],
        )
        if not rows:
            return None
        task_id, ends, state, claim_id, lease_until = rows[0]
        if result and state in ("running", "cancelled"):
            self._x("BEGIN")
            try:
                updated = state if state == "cancelled" else result
                self._x("UPDATE ops_bookings SET state = ?, result = ? WHERE id = ?", [updated, result, job_id])
                self._x("UPDATE ops_claims SET released = ?, release_note = ? WHERE id = ? AND released IS NULL",
                        [now, "Node reported " + result, claim_id])
                self._x("COMMIT")
            except BaseException:
                self._x("ROLLBACK")
                raise
            self.ops_grant(now)
            return None
        if state != "running" or lease_until <= now or ends <= now + 5 or not eligible(task_id):
            return None
        deadline = min(ends, now + LEASE_SECONDS)
        self._x("BEGIN")
        try:
            live = self._x("UPDATE ops_claims SET expires = ? WHERE id = ? AND released IS NULL AND expires > ? RETURNING id",
                           [deadline, claim_id, now])
            if live:
                self._x("UPDATE ops_bookings SET lease_until = ? WHERE id = ?", [deadline, job_id])
            self._x("COMMIT")
        except BaseException:
            self._x("ROLLBACK")
            raise
        return self._node_job(job_id, task_id, claim_id, deadline, now) if live else None

    @staticmethod
    def _node_job(bid, task_id, claim_id, deadline, now):
        return {"id": bid, "task_id": task_id, "claim_id": claim_id, "lease_seconds": deadline - now}
