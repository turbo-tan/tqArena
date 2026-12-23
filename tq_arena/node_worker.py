"""Poll tqArena for time-bounded runs of a locally installed tqserve preset."""
import argparse
import asyncio
from contextlib import suppress
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import signal
import ssl
import stat
import subprocess
import sys
import time
from urllib.parse import urlsplit

import httpx

POLL_INTERVAL = 2
HTTP_TIMEOUT = 3
STOP_MARGIN = 5


def hub_url(value):
    url = urlsplit(value)
    if not url.hostname or url.username or url.password or url.query or url.fragment or url.path not in ("", "/"):
        raise ValueError("Hub must be a URL origin")
    if url.scheme != "https":
        try:
            loopback = ipaddress.ip_address(url.hostname).is_loopback
        except ValueError:
            loopback = False
        if url.scheme != "http" or not loopback:
            raise ValueError("Hub must use HTTPS")
    return value.rstrip("/")


def read_key(path):
    path = Path(path).expanduser()
    with path.open() as file:
        meta = os.fstat(file.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_mode & 0o077 or meta.st_uid != os.getuid():
            raise ValueError("The key requires a regular owner-only file")
        key = file.read(129).strip()
    if not key.startswith("tqan_") or len(key) != 81 or any(c.isspace() for c in key):
        raise ValueError("Use an enrolled node key")
    return key


def load_preset(path):
    args = json.loads(Path(path).expanduser().read_text())
    if not isinstance(args, list) or not args or any(not isinstance(arg, str) or "\0" in arg for arg in args):
        raise ValueError("The preset must be a JSON array of tqserve arguments")
    executable = Path(args[0])
    if (not executable.is_absolute() or executable.name != "tqserve" or not executable.is_file()
            or not os.access(executable, os.X_OK)):
        raise ValueError("The preset must begin with an absolute path to the local tqserve binary")
    if any(arg == flag or arg.startswith(flag + "=") for arg in args[1:]
           for flag in ("--host", "--monitor-host", "--state-listen")):
        raise ValueError("The node sets the listener address")
    return [*args, "--host", "127.0.0.1"]


def stop_process(process):
    if process.poll() is not None:
        return
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


async def poll(client, payload):
    async with asyncio.timeout(HTTP_TIMEOUT):
        return await client.post("/node/v1/poll", json=payload)


async def supervise(client, preset, stopping):
    process, job, result, deadline = None, None, None, 0
    try:
        while not stopping():
            now = time.monotonic()
            if process is not None:
                if process.poll() is not None:
                    result = "completed" if process.returncode == 0 else "failed"
                    process = None
                elif now + HTTP_TIMEOUT >= deadline:
                    stop_process(process)
                    process, result = None, "stopped"
            payload = {"job_id": job} if job else {}
            if result:
                payload["result"] = result
            try:
                response = await poll(client, payload)
                if response.status_code in (401, 403):
                    raise PermissionError("The node credential is unavailable or revoked")
                response.raise_for_status()
                assignment = response.json()["job"]
            except (httpx.HTTPError, TimeoutError):
                await asyncio.sleep(POLL_INTERVAL)
                continue
            if result:
                job, result = None, None
            elif assignment is None and process is not None:
                stop_process(process)
                process, result = None, "stopped"
            elif assignment:
                if job and assignment["id"] != job:
                    raise RuntimeError("Unexpected change to the node's active lease")
                job = assignment["id"]
                deadline = now + assignment["lease_seconds"] - STOP_MARGIN
                if process is None and time.monotonic() < deadline:
                    print(f"Running booking {job} for task {assignment['task_id']}", flush=True)
                    try:
                        process = subprocess.Popen(preset, stdin=subprocess.DEVNULL, start_new_session=True)
                    except OSError:
                        result = "failed"
                elif process is None:
                    result = "stopped"
            await asyncio.sleep(POLL_INTERVAL)
    finally:
        if process is not None:
            stop_process(process)
        if job:
            try:
                await poll(client, {"job_id": job, "result": result or "stopped"})
            except (httpx.HTTPError, TimeoutError):
                pass


async def connect(hub, key, ca, preset, stopping):
    async with httpx.AsyncClient(base_url=hub, verify=ca, timeout=HTTP_TIMEOUT, trust_env=False,
                                 headers={"Authorization": "Bearer " + key}) as client:
        await supervise(client, preset, stopping)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hub", required=True)
    parser.add_argument("--key-file", required=True)
    parser.add_argument("--preset", required=True)
    parser.add_argument("--ca", help="Private CA certificate for the HTTPS hub")
    args = parser.parse_args()
    stop = False

    def request_stop(*_):
        nonlocal stop
        stop = True

    try:
        hub, key, preset = hub_url(args.hub), read_key(args.key_file), load_preset(args.preset)
        ca = ssl.create_default_context(cafile=args.ca) if args.ca else True
        lock_path = Path(args.key_file).expanduser().with_suffix(".lock")
        with os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            signal.signal(signal.SIGINT, request_stop)
            signal.signal(signal.SIGTERM, request_stop)
            asyncio.run(connect(hub, key, ca, preset, lambda: stop))
    except (ValueError, OSError, PermissionError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
