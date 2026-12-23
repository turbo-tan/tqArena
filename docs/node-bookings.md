# Task machine bookings and execution nodes

A task can reserve one CPU or GPU resource for a future time window. Open a
task in **Tasks** and choose **Book a machine**. Set a future start or choose
**Start now**, then choose when the booking ends. The task card shows its machine,
window and claim ID. **Tasks > Machines** lists upcoming bookings and links back
to the tasks. Existing slot claims and renewals must end before the next
booking. A booked node gets its window ahead of ordinary slot waiters.

Bookings belong to the Ops board that accepted them. Install this feature on
the authoritative Ops instance after the fleet cutover. Until then, use a
separate Ops data directory for rehearsals. A shadow board's reservations
cannot exclude jobs on the legacy board.

Open **Tasks > Calendar**, or the calendar link in a task or on the Machines tab. **Day**, **Week**, and **Work week**
show an hour grid, with overlapping events beside each other. Click a
half-hour cell to prefill its start time. **Agenda** shows a compact list.
**Options** filters by machine or resource. You see task bookings and machine claims from
the same Ops ledger.

Choose **Book a machine** or a date's **+**, select an open task, and set the start
and end. Repeat every day, every weekday, or every week, up to 24 occurrences.
The browser's time zone controls the wall-clock time across daylight-saving
changes. If any occurrence conflicts, Arena leaves the entire series unsaved.
Open a booking to cancel just that occurrence or cancel it and the rest of its
series. A task with future occurrences stays reserved for its node. Cancel
remaining occurrences and wait for active node work to stop before approving
the task as done.

## Provision a node

1. Enable Ops on Arena with `TQ_ARENA_OPS=1`. Set up the owner vault and serve
   Arena behind its HTTPS frontend with a certificate the node trusts. Register
   the machine in **Tasks > Machines**.
2. In a task, open **Machine programs**, select its machine and resource, and
   choose **Make a key**. Use **Copy key** to put the one-time key into a file owned by the node account with
   mode 0600. Each node identity is scoped to one machine and one resource.
3. On that machine, install tqArena's Python package and a local tqserve binary.
   Set up a dedicated non-root service account. Give it read access to the
   selected model and the minimum device and filesystem permissions for that
   resource. Use a CPU-only build and restrict GPU device access for a CPU node.
4. Save the local argv in a JSON file. Arena never supplies command arguments,
   executable names, environment overrides, or files to the node.

   ```json
   ["/opt/tqllm/bin/tqserve", "--model", "/models/approved.gguf", "--port", "8086"]
   ```

5. Run the worker under a service manager on the node.

   ```sh
   python -m tq_arena.node_worker --hub https://arena.example.net \
     --key-file /etc/tqarena-node/node.key --preset /etc/tqarena-node/tqserve.json
   ```

   Use `--ca /path/to/ca.pem` for a private certificate authority. The worker
   verifies the hub's hostname and certificate and opens no incoming control
   port. It appends `--host 127.0.0.1` to the installed tqserve preset. Use your
   existing authenticated inference proxy or SSH tunnel if clients need the
   node's model API. For a Linux systemd service, use `KillMode=control-group`
   so the preset is terminated if the worker itself is killed.

## What runs

The node polls `POST /node/v1/poll` with its bearer key. A lease returns only
the booking ID, task ID, claim ID and remaining lease time. The server verifies
the booking window, machine, resource and task state before it issues or renews
a lease. Each booking starts at most once. A node that misses a booking leaves
it expired, and a lost lease needs an operator to cancel and rebook.

The node stops its preset when the booking is cancelled, the task stops being
eligible, the key is revoked or the short lease expires. It sends its result
after the child exits. The task keeps its normal review workflow. The booking
status is separate from completion of the task itself.

Credentials are hashed in Arena. Owner session and CSRF checks protect booking,
enrollment and revocation. A node key can only poll and report the outcome of
its own lease. Keep legacy `TQ_ARENA_OPS_OPEN` disabled at a production hub
exposed beyond a trusted slots network. Worker communication over HTTP is
accepted only in test mode on loopback. The node client also refuses a remote
HTTP hub.

## Verify on disposable data

The backend tests exercise overlap prevention, machine scope, cancellation,
revocation and a real spawned fixture process. The mobile test creates a
booking, enrolls a test key and follows its link from the Machines tab.

```sh
uv run --no-sync python -m pytest -q tests/test_node_bookings.py tests/test_ops_compat.py
```
