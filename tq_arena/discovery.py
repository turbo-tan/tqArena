"""Find chat connections on the Arena host without sending completion requests."""

import argparse
import asyncio
import hashlib
import json
import stat
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from fastapi import APIRouter, HTTPException, Request

from . import startup
from .engine import is_wsl, port_free
from .listen import listener_copy
from .local_owner import host_routes

PORTS = ((8086, "tqllm", "tqserve"), (8090, "tqllm", "tqserve"),
         (8080, "llama.cpp", "llama.cpp"), (8000, "vllm", "vLLM"),
         (11434, "openai", "Ollama"))
CLIENTS = (("opencode", "OpenCode", "Enroll with the OpenCode connector to attach sessions."),
           ("claude", "Claude Code", "Connect through the Claude CLI provider bridge."),
           ("pi", "Pi", "Use Arena as a model provider for Pi."),
           ("hermes", "Hermes", "Add Arena as an OpenAI-compatible endpoint."),
           ("openclaw", "OpenClaw", "Add Arena as an OpenAI-compatible endpoint."))


def identity(engine):
    return engine["kind"], engine["base_url"].rstrip("/")


def live_leases(root):
    """POSIX only. A lease is a hint, never a source of credentials or URLs."""
    if os.name != "posix":
        return
    try:
        paths = list(root.glob("*.json"))
    except OSError:
        return
    for path in paths:
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                info = os.fstat(stream.fileno())
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_mode & 0o077 or info.st_size > 16384):
                    continue
                lease = json.loads(stream.read(16385))
            if not isinstance(lease, dict) or lease.get("host") != "127.0.0.1":
                continue
            pid, port = lease["pid"], lease["port"]
            requested, active = lease["requested_context"], lease["active_context"]
            if (not all(type(n) is int and n > 0 for n in (pid, port, requested, active))
                    or port > 65535 or path.name != f"{port}.json"
                    or not isinstance(lease["model_id"], str) or not lease["model_id"].strip()):
                continue
            os.kill(pid, 0)
            yield port, lease
        except (OSError, ValueError, KeyError, OverflowError, RecursionError):
            continue


def local_candidates():
    host = "host.docker.internal" if Path("/.dockerenv").exists() else "127.0.0.1"
    return [{"id": f"local-{port}", "kind": kind, "name": label,
             "base_url": f"http://{host}:{port}/v1", "model": ""}
            for port, kind, label in PORTS]


def is_local_candidate(engine):
    if engine.get("base_url") == "mock":
        return True
    url = urlsplit(engine.get("base_url", ""))
    return url.scheme in ("http", "https") and url.hostname in ("127.0.0.1", "::1", "localhost", "host.docker.internal")


async def models_for(server, engine):
    try:
        if engine["base_url"] == "mock":
            data = await server._models(engine)
        elif engine["kind"] == "codex":
            data = await asyncio.wait_for(server._models(engine), 5)
        else:
            async with httpx.AsyncClient(timeout=1.5, trust_env=False) as client:
                response = await client.get(engine["base_url"].rstrip("/") + "/models", headers=server._auth(engine))
                if response.status_code in (401, 403):
                    return [], "sign_in"
                response.raise_for_status()
                data = response.json()
        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return [], "setup"
        models = list(dict.fromkeys(
            row["id"] for row in items
            if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].strip()
            and row.get("type") != "embedding" and not row["id"].startswith("mock-embed")
        ))[:100]
        return models, "ready" if models else "setup"
    except (httpx.HTTPError, ValueError, RuntimeError, TimeoutError, AttributeError):
        return [], "sign_in" if engine["kind"] == "codex" else "setup"


def explicit_local_endpoint(address):
    parsed = urlsplit(address if "://" in address else "http://" + address)
    if (parsed.scheme not in ("http", "https")
            or parsed.hostname not in ("localhost", "127.0.0.1", "::1", "host.docker.internal")
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment):
        raise ValueError("Use a local HTTP(S) model endpoint without credentials, a query, or a fragment")
    if parsed.port is not None and not 1 <= parsed.port <= 65535:
        raise ValueError("Use a valid endpoint port")
    return urlunsplit((parsed.scheme, parsed.netloc.lower(), parsed.path.rstrip("/") or "/v1", "", ""))


async def discover(server, scan_clients=True, endpoint=None):
    configured = {identity(e): e for e in server.load_config()["engines"]}
    candidates = {identity(e): e for e in local_candidates()}
    leases = {}
    if not getattr(server, "TEST_MODE", False):
        for port, lease in live_leases(Path.home() / ".local/state/tqllm/servers"):
            candidate = {"id": f"local-{port}", "name": "tqserve", "kind": "tqllm",
                         "base_url": f"http://127.0.0.1:{port}/v1", "model": lease["model_id"]}
            leases[identity(candidate)] = lease
            candidates[identity(candidate)] = candidate
            if len(leases) >= 32:
                break
    candidates.update(configured)
    if endpoint:
        candidates = {key: engine for key, engine in candidates.items() if key[1] == endpoint}
        if not candidates:
            engine = {"kind": "openai", "base_url": endpoint, "name": "Local model server", "model": ""}
            candidates[identity(engine)] = engine
    if scan_clients and shutil.which(os.environ.get("TQ_ARENA_CODEX_BIN", "codex")):
        candidates.setdefault(("codex", "codex"), {
            "id": "local-codex", "kind": "codex", "name": "Codex",
            "base_url": "codex", "model": "", "metrics_mode": "usage_only",
        })

    async def inspect(key, engine):
        existing = key in configured
        if engine.get("role") == "embedding":
            return None
        if is_local_candidate(engine) or (scan_clients and engine["kind"] == "codex"):
            models, status = await models_for(server, engine)
        else:
            models, status = [], "configured"
        if not existing and status == "setup":
            return None
        details = {}
        lease = leases.get(key)
        if lease and status == "ready":
            if lease["model_id"] not in models:
                if not existing:
                    return None
            else:
                active = lease["active_context"]
                if active < lease["requested_context"] and lease.get("reduced_context_consented") is not True:
                    return None
                details = {"active_context": active, "requested_context": lease["requested_context"]}
        token = hashlib.sha256(repr(key).encode()).hexdigest()[:24]
        return {**details, "id": token, "name": engine["name"], "address": engine["base_url"],
                "engine_id": engine["id"] if existing else None,
                "model": engine.get("model", ""), "models": models, "status": status, "_engine": engine}

    rows = [row for row in await asyncio.gather(*(inspect(k, e) for k, e in candidates.items())) if row]
    clients = [{"name": name, "status": "setup", "detail": detail}
               for command, name, detail in CLIENTS if scan_clients and shutil.which(command)]
    return rows, clients


def save_selection(server, row, model, startup=False):
    if row["status"] != "ready" or model not in row["models"]:
        raise HTTPException(422, "Choose a model from a ready connection")
    config = server.load_config()
    candidate = row["_engine"]
    saved = next((e for e in config["engines"] if identity(e) == identity(candidate)), None)
    added = saved is None
    if added:
        saved = {**candidate, "id": "discovered-" + row["id"], "model": model}
        config["engines"].append(saved)
    selected = {"engine_id": saved["id"], "model": model}
    changed_default = startup and selected != config.get("startup_model")
    if changed_default:
        config["startup_model"] = selected
    if added or changed_default:
        server.save_config(config)
    return selected


def auto_selection(rows, startup, model):
    eligible = [row for row in rows if row["status"] == "ready"
                and row["_engine"]["base_url"] != "mock" and (model is None or model in row["models"])]
    if not eligible:
        return None, None
    saved = next((row for row in eligible if row["engine_id"] and row["engine_id"] == startup.get("engine_id")
                  and startup.get("model") in row["models"]), None)
    row = saved or next((row for row in eligible if row["engine_id"]), eligible[0])
    selected = startup["model"] if saved else row["model"]
    return row, model or (selected if selected in row["models"] else row["models"][0])


def install(server):
    router, host = APIRouter(), host_routes(server)

    @router.get("/api/setup/discovery")
    async def list_candidates(clients: bool = True):
        rows, tools = await discover(server, clients)
        return {"connections": [{k: v for k, v in row.items() if k != "_engine"} for row in rows], "clients": tools}

    @router.post("/api/setup/discovery", dependencies=host)
    async def connect(request: Request):
        value = await request.json()
        if not isinstance(value, dict):
            raise HTTPException(422, "Invalid connection selection")
        rows, _ = await discover(server, scan_clients=value.get("clients") is True)
        row = next((row for row in rows if row["id"] == value.get("id")), None)
        if row is None:
            raise HTTPException(404, "This connection is no longer available")
        return save_selection(server, row, value.get("model"))

    server.app.include_router(router)


def responding(port):
    """A tqArena answers on this port of this computer."""
    try:
        with httpx.Client(timeout=0.5, trust_env=False) as client:
            return client.get(f"http://127.0.0.1:{port}/api/auth/status").json().get("configured") in (True, False)
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


def open_browser(url):
    """Open the page where the person sits. Without a screen there is only the printed address."""
    if is_wsl() and shutil.which("explorer.exe"):
        subprocess.run(["explorer.exe", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)  # the browser of Windows
    elif sys.platform != "linux" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        webbrowser.open(url)


def open_local(server, port, url, no_open, serve=False, log_level=None):
    print(url, flush=True)
    if no_open and not serve:
        return
    if responding(port) or url.startswith((startup.running(server.DATA) or "-") + "/"):
        if not no_open:
            open_browser(url)
        return
    if not port_free(port):
        raise SystemExit(f"Port {port} is already in use. Choose another port with --port.")

    def open_when_ready():
        for _ in range(150):
            if responding(port):
                open_browser(url)
                return
            time.sleep(0.2)

    import uvicorn

    server.app.state.port = port
    problem = server.startup_problem()
    if problem:
        raise SystemExit(problem)
    startup.remember(server.DATA, "127.0.0.1", port)
    if not no_open:
        threading.Thread(target=open_when_ready, daemon=True).start()
    if hasattr(signal, "SIGHUP"):  # the terminal window is closed: end like Ctrl+C, so that the model stops too
        signal.signal(signal.SIGHUP, lambda *_: os.kill(os.getpid(), signal.SIGTERM))
    uvicorn.run(server.app, host="127.0.0.1", port=port, ws_max_size=1024 * 1024, log_level=log_level,
                timeout_graceful_shutdown=5)


def usable_port(first=7860):
    """The first port from here on that is free, or where a tqArena answers already."""
    for port in range(first, first + 100):
        if responding(port) or port_free(port):
            return port
    raise SystemExit("No free port was found. Choose one with --port.")


def launch(server, first=7860):
    """`tqarena` without options: open the tqArena that runs already, else start one on the first free port."""
    if url := startup.running(server.DATA):  # on whichever port it was started
        print(f"tqArena is already running at {url}")
        return open_browser(url)
    port = usable_port(first)
    print("tqArena is already running. It opens in your browser:" if responding(port)
          else "tqArena opens in your browser. Keep this window open while you use it; Ctrl+C stops it.")
    open_local(server, port, f"http://127.0.0.1:{port}/", False, log_level="warning")


def place(server, port, serve):
    """(port, address) for `tqarena setup`: the tqArena of this data folder with the address it has, also https; else the
    port that was asked for; else the first one that can be used."""
    url = startup.running(server.DATA)
    if url and port in (None, urlsplit(url).port):
        return urlsplit(url).port, url
    port = port or (usable_port() if serve else 7860)
    return port, f"http://127.0.0.1:{port}"


def command(server, name, *argv):
    """`tqarena setup` and `tqarena doctor`."""
    if name == "doctor":
        from . import doctor
        raise SystemExit(doctor.cli(server, argv))
    return cli(server, argv)


def cli(server, argv):
    parser = argparse.ArgumentParser(prog="tqarena setup")
    parser.add_argument("--port", type=int, help="Browser port for the Arena service (default 7860, or the next free one)")
    parser.add_argument("--no-open", action="store_true", help="Print the URL without opening a browser")
    parser.add_argument("--serve", action="store_true", help="Start Arena on loopback after setup even with --no-open")
    parser.add_argument("--guided", action="store_true", help="Open the connection wizard without a terminal prompt")
    parser.add_argument("--auto", action="store_true", help="Select a ready local model without a prompt")
    parser.add_argument("--endpoint", help="Discover a specific loopback model server, e.g. 127.0.0.1:8086")
    parser.add_argument("--model", help="Exact model ID to select with --auto")
    parser.add_argument("--unlock-file", help="Private two-line Arena credential file for unattended setup")
    args = parser.parse_args(argv)
    if (copy := listener_copy(Path.home())).exists():  # after an update: the agents' listener is of the same version
        copy.write_bytes(Path(__file__).with_name("listen.py").read_bytes())
    if not args.auto and (args.endpoint or args.model or args.unlock_file):
        parser.error("--endpoint, --model, and --unlock-file require --auto")
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("Choose a valid TCP port")
    args.port, base = place(server, args.port, args.serve or not args.no_open)
    if args.guided:
        if args.auto:
            parser.error("Choose either --guided or --auto")
        return open_local(server, args.port, f"{base}/?setup=1", args.no_open, args.serve)
    if args.auto:
        unlocked_for_setup = False
        try:
            if server.vault.configured and not server.vault.unlocked:
                if not args.unlock_file:
                    parser.error("The vault is locked. Provide a private --unlock-file for unattended setup.")
                from .local_owner import read_unlock_file
                server.vault.login(*read_unlock_file(args.unlock_file))
                unlocked_for_setup = True
            endpoint = explicit_local_endpoint(args.endpoint) if args.endpoint else None
            rows, _ = asyncio.run(discover(server, scan_clients=False, endpoint=endpoint))
            row, selected_model = auto_selection(rows, server.load_config().get("startup_model") or {}, args.model)
            if row is None:
                parser.exit(1, "No matching local chat model is ready. Start the model server and run setup again.\n")
            selected = save_selection(server, row, selected_model, startup=True)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        finally:
            if unlocked_for_setup:
                server.vault.lock()
        query = urlencode({"start_model": selected["model"], "connection": selected["engine_id"]})
        print(f"Default model: {selected['model']} ({row['name']})", flush=True)
        return open_local(server, args.port, f"{base}/?{query}", args.no_open, args.serve)
    if server.vault.configured and not server.vault.unlocked:
        print(f"Sign in at {base}/?setup=1 to use discovery with the encrypted configuration.")
        return open_local(server, args.port, f"{base}/?setup=1", args.no_open, args.serve)
    rows, clients = asyncio.run(discover(server))
    ready = []
    for row in rows:
        print(f"{row['name']} ({row['address']}): {row['status'].replace('_', ' ').title()}")
        if row["status"] == "ready":
            ready.extend((row, model) for model in row["models"])
    for client in clients:
        print(f"{client['name']}: Setup needed. {client['detail']}")
    url = f"{base}/?setup=1"
    if ready:
        for index, (row, model) in enumerate(ready, 1):
            print(f"  {index}. {row['name']} / {model}")
        try:
            choice = input("Start chatting with which model? [1, or q to quit] ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if choice.lower() == "q":
            return
        if choice and (not choice.isdecimal() or not 1 <= int(choice) <= len(ready)):
            parser.error("Choose a listed model")
        row, model = ready[int(choice or "1") - 1]
        selected = save_selection(server, row, model)
        url = f"{base}/?" + urlencode({"start_model": selected["model"], "connection": selected["engine_id"]})
    open_local(server, args.port, url, args.no_open, args.serve)
