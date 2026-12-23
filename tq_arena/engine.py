"""The tqLLM engine that comes with tqArena (the `engine` extra): check this computer, offer a model, download, start, stop.

tqArena owns only an engine that it started itself: a child process, written down in <data>/engine.json with its process
number and start time, so a leftover after a crash is found again. Every other server is left alone.
The model is the engine's own default for the graphics card. There is no list of models here: which files, where they go
and whether the driver fits comes from the tqllm package that is installed beside tqArena.
"""
import asyncio
import atexit
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from .local_owner import host_owner
from .vault import VaultUnavailable

ENGINE_ID = "tqarena-engine"
NAME = "tqLLM on this computer"
SITE = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")  # the same setting as the download program
PORT, NEXT_PORT = 8086, 8088  # 8087 is where a picture server is looked for
MIN_CARD_GB = 15   # the smallest card in the engine's own catalog; `tqllm` does not report a minimum yet
MIN_SHARED_GB = 22  # 24 GB sold, less what the system keeps: Macs and boards whose graphics chip uses the main memory
KEEP_FREE = 0.10   # part of the disk that stays free
NEEDED = ("linux_plan", "plan", "models_dir", "gpu_query", "driver_problem", "libcuda_loads", "server")
STOP_SECONDS = 30


def engine_cli():
    """The command module of the installed tqllm package, or None."""
    try:
        from tqllm import cli
    except ImportError:
        return None
    return cli


def is_wsl():
    return "microsoft" in platform.release().lower()


def memory_gb():
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    except (ValueError, OSError, AttributeError):
        return 0.0


def first_card(text):
    """(name, GB) of the first card in the engine's `driver, name, MiB` lines. GB is None when the chip shares the main memory."""
    parts = [part.strip() for part in text.strip().splitlines()[0].split(",")]
    try:
        return parts[1], float(parts[-1]) / 1024
    except ValueError:
        return parts[1], None


def free_card_gb():
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return round(float(out.split()[0]) / 1024, 1)
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def remote_size(repo, name):
    """Bytes of a file on the download site. Asks for its headers only."""
    with httpx.Client(timeout=15, follow_redirects=True, headers={"Accept-Encoding": "identity"}) as client:
        answer = client.head(f"{SITE}/{repo}/resolve/main/{name}")
    answer.raise_for_status()
    for step in (*answer.history, answer):
        if step.headers.get("x-linked-size"):
            return int(step.headers["x-linked-size"])
    return int(answer.headers["content-length"])


def disk(folder):
    """(free, total) bytes of the disk that holds a folder which may not exist yet."""
    while not folder.exists() and folder != folder.parent:
        folder = folder.parent
    usage = shutil.disk_usage(folder)
    return usage.free, usage.total


def inspect(cli=None):
    """What this computer can run: {"state": not_installed | unsupported | driver | no_model | offline | offer, ...}. Changes nothing."""
    cli = cli or engine_cli()
    if cli is None:
        return {"state": "not_installed"}
    if not all(hasattr(cli, name) for name in NEEDED) or not cli.server().exists():
        return {"state": "unsupported", "message": "This tqLLM and this tqArena do not fit together. Update both with: uv tool upgrade tq-arena"}
    if sys.platform == "darwin":
        card, size = "this Mac", None
        plan = cli.plan
    else:
        smi = cli.gpu_query()
        problem = cli.driver_problem(smi, cli.libcuda_loads())
        if problem:
            if is_wsl():
                problem = "Install or update the NVIDIA driver in Windows (580 or newer), restart Windows, then check again. Do not install a driver inside Ubuntu."
            return {"state": "driver", "message": problem[:1].upper() + problem[1:].rstrip(".")
                    + ". Without such a card, connect a model server on another computer."}
        card, size = first_card(smi)

        def plan():
            return cli.linux_plan(size or 0)[0]
    machine = {"card": card, "memory_gb": round(size if size is not None else memory_gb())}
    if (size is not None and size < MIN_CARD_GB) or (size is None and memory_gb() < MIN_SHARED_GB):
        return {"state": "no_model", "machine": machine,
                "message": f"There is no tested model for {card} with {machine['memory_gb']} GB of memory yet. You can connect a model server on another computer."}
    folder = cli.models_dir()
    unreachable = {"state": "offline", "machine": machine, "message": "The download site did not answer. Check the internet connection, then check again."}
    try:
        files = [{"repo": repo, "name": name, "local": (folder / name).exists()} for repo, name in plan()]
        for item in files:
            item["size"] = (folder / item["name"]).stat().st_size if item["local"] else remote_size(item["repo"], item["name"])
    except (SystemExit, httpx.HTTPError, KeyError, ValueError):  # the engine ends the program when it finds no file
        return unreachable
    missing = sum(item["size"] for item in files if not item["local"])
    free, total = disk(folder)
    return {"state": "offer", "machine": machine, "model": Path(files[0]["name"]).stem, "files": files, "folder": str(folder),
            "download_bytes": missing, "total_bytes": sum(item["size"] for item in files), "free_bytes": free,
            "fits_disk": not missing or free - missing >= KEEP_FREE * total}


def downloaded(offer):
    """Bytes of the offer that are on the disk, half-written files included."""
    folder, done = Path(offer["folder"]), 0
    for item in offer["files"]:
        path = folder / item["name"]
        try:
            if path.exists():
                done += path.stat().st_size
                continue
            parts = (folder / ".cache/huggingface/download" / item["name"]).parent.glob("*.incomplete")
            # The site's program names a half-written file after its content, so the largest one that fits is taken.
            done += max((size for size in (part.stat().st_size for part in parts) if size <= item["size"]), default=0)
        except OSError:
            continue
    return done


def started_at(pid):
    """When a living process began, in words that never repeat for the same number; None when it is gone."""
    try:
        if sys.platform == "linux":
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            return None if fields[0] == "Z" else Path("/proc/sys/kernel/random/boot_id").read_text().strip() + ":" + fields[19]
        return subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=5).stdout.strip() or None
    except (OSError, IndexError, subprocess.SubprocessError):
        return None


def port_free(port):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
        return False
    except OSError:
        pass
    with socket.socket() as sock:
        if os.name == "posix":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # a closed server's old connections do not count
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def free_port(first, following):
    return next((port for port in (first, *range(following, following + 100)) if port_free(port)), None)


def served_models(port):
    """The model names of the server on a port of this computer; None while nothing useful answers."""
    try:
        with httpx.Client(timeout=2, trust_env=False) as client:
            answer = client.get(f"http://127.0.0.1:{port}/v1/models")
            answer.raise_for_status()
            return [row["id"] for row in answer.json()["data"]] or None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


class LocalEngine:
    def __init__(self, server):
        self.server = server
        self.phase = None  # downloading, starting, running, failed; None: nothing is going on
        self.found = self.offer = self.task = self.proc = None
        self.port = self.model = self.message = None
        self.turn = asyncio.Lock()
        self.owns = False  # another command on the same data folder (tq-arena setup) must not end the engine when it exits

    @property
    def record_file(self):
        return self.server.DATA / "engine.json"

    @property
    def log_file(self):
        return self.server.DATA / "engine.log"

    def record(self):
        try:
            value = json.loads(self.record_file.read_text())
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def write(self, **changes):
        self.server._atomic_json(self.record_file, {**self.record(), **changes})

    # The process

    def pid(self):
        """The process that this tqArena or an earlier one started, while it lives."""
        if self.proc is not None and self.proc.poll() is not None:
            return None
        saved = self.record().get("process") or {}
        pid, started = saved.get("pid"), saved.get("started")
        return pid if isinstance(pid, int) and started and started_at(pid) == started else None

    def launch(self, *args, port=None):
        """Run the tqllm command of this Python in its own process group, output to the log."""
        self.owns = True
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(os.open(self.log_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as log:
            self.proc = subprocess.Popen([sys.executable, "-m", "tqllm.cli", *args], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                         env={**os.environ, "HF_HUB_DISABLE_PROGRESS_BARS": "1", "PYTHONUNBUFFERED": "1"}, start_new_session=True)
        self.write(process={"pid": self.proc.pid, "started": started_at(self.proc.pid), "port": port})

    def end_process(self):
        """End our own process and wait until it is gone. Blocks for up to STOP_SECONDS."""
        for sign, seconds in ((signal.SIGTERM, STOP_SECONDS), (getattr(signal, "SIGKILL", signal.SIGTERM), 5)):
            pid = self.pid()
            if pid is None:
                break
            try:
                os.killpg(pid, sign)
            except ProcessLookupError:
                break
            deadline = time.monotonic() + seconds
            while self.pid() is not None and time.monotonic() < deadline:
                time.sleep(0.1)
        if self.pid() is None:
            if self.proc is not None:
                self.proc.wait()  # it has ended: this clears its entry from the list of processes
            self.proc = None
            if self.record().get("process"):
                self.write(process=None)

    def leave(self):
        if self.owns:
            self.end_process()

    def last_words(self):
        try:
            lines = self.log_file.read_text(errors="replace").splitlines()
        except OSError:
            return ""
        return "\n".join(line[:300] for line in lines if line.strip())[-3000:]

    # The work

    def fail(self, message):
        self.phase, self.message = "failed", message
        self.found = None  # part of the files may be here now, or the driver gone

    async def look(self, refresh=False):
        if refresh or self.found is None:
            self.found = await asyncio.to_thread(inspect)
        return self.found

    async def begin(self, offer):
        """Download what is missing, start the engine, then watch it."""
        self.offer, self.message, self.model = offer, None, None
        self.phase = "downloading" if offer["download_bytes"] else "starting"
        self.task = asyncio.create_task(self.work(offer))

    async def work(self, offer):
        try:
            if offer["download_bytes"]:
                self.launch("pull")
                while self.pid() is not None:
                    await asyncio.sleep(0.5)
                folder = Path(offer["folder"])
                if self.proc.returncode or not all((folder / item["name"]).exists() for item in offer["files"]):
                    return self.fail("The download stopped before it was complete. Try again: it goes on where it stopped.")
            self.phase = "starting"
            self.port = free_port(PORT, NEXT_PORT)
            if self.port is None:
                return self.fail("No free port was found for the model.")
            self.launch("serve", "--foreground", "--host", "127.0.0.1", "--port", str(self.port),
                        "--name", offer["model"], port=self.port)  # else every model is called "tqllm"
            await self.watch()
        except OSError as exc:
            self.fail(f"The model could not be started: {exc}")

    async def watch(self):
        """Wait until the engine answers, connect it, and notice when it ends."""
        while self.pid() is not None:
            if self.phase == "starting":
                models = await asyncio.to_thread(served_models, self.port)
                if models:
                    self.model = models[0]
                    self.write(autostart=True)
                    try:
                        self.connect()
                    except (VaultUnavailable, ValueError):
                        pass  # the settings are locked: the page connects it after the sign-in
                    self.phase = "running"
            await asyncio.sleep(1)
        self.fail("The model stopped by itself." if self.phase == "running" else "The model did not start.")

    def connect(self):
        """Save the engine as a connection, or correct the saved one after the port or the model has changed."""
        config = self.server.load_config()
        engine = {"id": ENGINE_ID, "name": NAME, "kind": "tqllm", "base_url": f"http://127.0.0.1:{self.port}/v1", "model": self.model}
        saved = next((item for item in config["engines"] if item["id"] == ENGINE_ID), None)
        if saved is None:
            config["engines"].insert(0, engine)
        elif all(saved.get(key) == engine[key] for key in ("base_url", "model")):
            return
        else:
            saved.update(base_url=engine["base_url"], model=engine["model"])
        self.server.save_config(config)

    async def stop(self):
        task, self.task = self.task, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await asyncio.to_thread(self.end_process)
        self.phase = self.message = None

    async def resume(self):
        """At the start of tqArena: take back an engine that a crash left behind, or start the agreed model again."""
        self.owns = True
        saved = self.record()
        port = (saved.get("process") or {}).get("port")
        if self.pid() is not None and port:
            self.port, self.phase, self.task = port, "starting", asyncio.create_task(self.watch())
            return
        await asyncio.to_thread(self.end_process)  # a download that was left behind; what it has written stays
        if not saved.get("autostart") or await asyncio.to_thread(served_models, PORT):
            return
        offer = await self.look()
        async with self.turn:
            if self.phase is None and offer["state"] == "offer" and not offer["download_bytes"]:
                await self.begin(offer)

    def status(self):
        value = {"phase": self.phase, "message": self.message, "chats": str(self.server.DATA), "engine_id": ENGINE_ID, "machine": self.found}
        if self.phase == "downloading":
            here = self.offer["total_bytes"] - self.offer["download_bytes"]
            value["progress"] = {"done": downloaded(self.offer) - here, "total": self.offer["download_bytes"]}
        if self.phase in ("starting", "running"):
            value.update(model=self.model, address=f"127.0.0.1:{self.port}" if self.port else None)
        if self.phase == "failed":
            value.update(log=self.last_words(), free_card_gb=free_card_gb())
        return value


def install(server):
    engine = LocalEngine(server)
    atexit.register(engine.leave)  # a second Ctrl+C ends the web server without its usual clean-up
    router = APIRouter(dependencies=[Depends(host_owner(server, "Only the owner, on this computer, can start or stop the model."))])

    @router.get("/api/local-engine")
    async def status(refresh: bool = False):
        if engine.phase in (None, "failed"):
            await engine.look(refresh)
        return await asyncio.to_thread(engine.status)

    @router.post("/api/local-engine/start")
    async def start(request: Request):
        """The person's yes. It names the model and the size that were shown; anything else on offer now is asked again."""
        agreed = await request.json()
        async with engine.turn:
            if engine.phase not in (None, "failed"):
                raise HTTPException(409, "The model is already being prepared.")
            offer = await engine.look(refresh=True)
            if offer["state"] != "offer":
                raise HTTPException(409, offer.get("message") or "The engine is not installed.")
            if not isinstance(agreed, dict) or (agreed.get("model"), agreed.get("download_bytes")) != (offer["model"], offer["download_bytes"]):
                raise HTTPException(409, "The offer has changed. Look at it again, then decide.")
            if not offer["fits_disk"]:
                raise HTTPException(409, "There is not enough free disk space. At least 10 percent of the disk stays free.")
            await engine.begin(offer)
        return await asyncio.to_thread(engine.status)

    @router.post("/api/local-engine/stop")
    async def stop():
        """Stop what tqArena started, also a download. It then stays off until somebody starts it."""
        async with engine.turn:
            engine.write(autostart=False)
            await engine.stop()
        await engine.look(refresh=True)
        return await asyncio.to_thread(engine.status)

    @router.post("/api/local-engine/connect")
    async def connect():
        if engine.phase != "running":
            raise HTTPException(409, "The model is not ready yet.")
        engine.connect()
        return {"engine_id": ENGINE_ID, "model": engine.model}

    server.app.include_router(router)
    return engine
