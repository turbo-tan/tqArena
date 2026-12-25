"""Read-only agent tools. Conversation input is restricted to the caller's visible turns."""
import asyncio
import ipaddress
import json
import os
import re
import signal
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from . import image_gen
from .link_fetch import fetch_public_link, page_text
from .redact import parse_ip, scrub_subprocess_env


def _schema(name, description, field=None):
    properties = {field: {"type": "string"}} if field else {}
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(properties),
                           "additionalProperties": False}}}


SCHEMAS = {s["function"]["name"]: s for s in (
    _schema("web_extract", "Read a public HTML or text URL and return its content as Markdown.", "url"),
    _schema("todo", "List Markdown checklist items in this conversation, with their checked state."),
    _schema("memory", "Find earlier visible conversation turns containing a phrase.", "query"),
    image_gen.SCHEMA,
)}


def timeout(name):
    """Seconds a tool call may take: a picture can need the image model loaded first. The margin lets the
    picture server's own timeout message arrive."""
    return image_gen.TIMEOUT_S + 10 if name == image_gen.NAME else 35


def allowed_engine(engine, model, *, local_only=False):
    url = engine.get("base_url", "")
    if url == "mock":
        return os.getenv("TQ_ARENA_TEST_MODE") == "1"
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return False
    host = (parsed.hostname or "").rstrip(".")
    # an llm-router that picks local models itself (TQ_ARENA_ROUTER=http://host:port/v1): only its routing names
    router = urlsplit(os.getenv("TQ_ARENA_ROUTER", ""))
    if router.hostname and (host.lower(), parsed.port) == (router.hostname.rstrip(".").lower(), router.port):
        return parsed.path.rstrip("/") == "/v1" and model in ({"auto-local"} if local_only else {"auto", "auto-local"})
    if host.lower() == "localhost":
        return engine.get("kind") == "tqllm"
    ip = parse_ip(host)
    if ip is None:
        return False
    if os.getenv("TQ_ARENA_TEST_MODE") == "1" and ip.is_loopback:
        return True
    networks = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
    return engine.get("kind") == "tqllm" and (
        ip.is_loopback or any(ip.version == net.version and ip in net for net in (ipaddress.ip_network(n) for n in networks))
    )


async def read(name, args, messages):
    params = SCHEMAS[name]["function"]["parameters"]
    if set(args) != set(params["required"]) or any(
        not isinstance(v, str) or not v.strip() or len(v) > 2048 for v in args.values()
    ):
        raise ValueError("Invalid arguments for " + name)
    if name == "web_extract":
        local_fixture = os.getenv("TQ_ARENA_TEST_MODE") == "1" and os.getenv("TQ_ARENA_TEST_LINK_LOCAL") == "1"
        url, mime, data, charset = await asyncio.to_thread(fetch_public_link, args["url"], allow_local=local_fixture)
        if mime == "application/pdf":
            raise ValueError("Use the document attachment tool to read a PDF")
        if mime == "text/plain":
            title, text = url, data.decode(charset or "utf-8", errors="replace")
        else:
            title, text = page_text(data, charset)
        return f"# {title or url}\n\nSource: {url}\n\n{text}"[:19000]
    turns = [m["content"] for m in messages if m.get("role") in {"user", "assistant"}
             and isinstance(m.get("content"), str)]
    if name == "todo":
        items = [{"done": flag.lower() == "x", "text": item[:500]} for text in turns
                 for flag, item in re.findall(r"(?m)^\s*[-*] \[([ xX])\] (.+)$", text)]
        return json.dumps(items[-25:])
    query = args["query"].casefold()
    return json.dumps([text[:1500] for text in turns[:-1] if query in text.casefold()][-5:])


# --- Confined Local Workspace Tools (owner-only, local tqserve/router) ---

WORKSPACE_MAX_OUT = 14000


def _ws_schema(name, description, properties, required):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


WORKSPACE_SCHEMAS = {
    s["function"]["name"]: s
    for s in (
        _ws_schema(
            "ws_list_dir",
            "List entries in a folder inside the active workspace (use '.' for the workspace root).",
            {"path": {"type": "string"}},
            ["path"],
        ),
        _ws_schema(
            "ws_read_file",
            "Read a 1-indexed line slice from a text file inside the active workspace.",
            {
                "path": {"type": "string"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"},
            },
            ["path"],
        ),
        _ws_schema(
            "ws_grep",
            "Search files inside the active workspace for a regex pattern.",
            {"pattern": {"type": "string"}, "path": {"type": "string"}},
            ["pattern"],
        ),
        _ws_schema(
            "ws_write_file",
            "Write or overwrite a text file inside the active workspace (outside .git).",
            {"path": {"type": "string"}, "content": {"type": "string"}},
            ["path", "content"],
        ),
        _ws_schema(
            "ws_run",
            "Run a shell command in the active workspace root (45s timeout).",
            {"command": {"type": "string"}},
            ["command"],
        ),
    )
}

WORKSPACE_READONLY_NAMES = {"ws_list_dir", "ws_read_file", "ws_grep"}


def _allowed_workspace_roots():
    env_roots = os.getenv("TQ_ARENA_WORKSPACES", "").strip()
    if env_roots:
        roots = [Path(os.path.expanduser(p)).resolve() for p in env_roots.split(":") if p.strip()]
    else:
        roots = [Path.home().resolve(), Path("/tmp").resolve()]
    return [r for r in roots if r.is_dir()]


PROJECT_PLACES = ("code", "projects", "src", "dev", "teamwork_projects")  # in the home folder


def list_workspace_roots():
    env_roots = os.getenv("TQ_ARENA_WORKSPACES", "").strip()
    if env_roots:
        return [{"label": Path(p).name or p, "path": str(Path(os.path.expanduser(p)).resolve())}
                for p in env_roots.split(":") if p.strip() and Path(os.path.expanduser(p)).is_dir()]
    root = Path(__file__).resolve().parents[1]
    here = [root, Path.cwd()] if (root / "pyproject.toml").is_file() else [Path.cwd()]  # not the folder of an installed copy
    home = Path.home().resolve()
    projects = [child for name in PROJECT_PLACES if (home / name).is_dir() for child in (home / name).iterdir()
                if not child.name.startswith(".") and (child / ".git").exists()]
    projects.sort(key=lambda child: (-_last_git_use(child), child.name.lower()))
    paths = dict.fromkeys(str(p.resolve()) for p in (*here, *projects, home) if p.is_dir())
    return [{"label": Path(p).name or p, "path": p} for p in paths]


def _last_git_use(folder):
    """When git last wrote here: a commit, a branch, a staged file. In a working copy .git is a file that names the place."""
    place = folder / ".git"
    try:
        if place.is_file():
            place = folder / place.read_text().removeprefix("gitdir:").strip()
    except (OSError, UnicodeDecodeError):
        return 0
    return max((f.stat().st_mtime for f in (place / "index", place / "HEAD") if f.is_file()), default=0)


def resolve_workspace_dir(raw_path):
    raw = str(raw_path or "").strip()
    if not raw:
        raise ValueError("Workspace path is required")
    p = Path(os.path.expanduser(raw)).resolve()
    roots = _allowed_workspace_roots()
    if not any(p == r or r in p.parents for r in roots):
        raise ValueError("This folder can not be used. Choose one inside " + " or ".join(map(str, roots)) + ".")
    if not p.is_dir():
        raise ValueError(f"There is no folder {p}.")
    return p


def _confine_ws(work: Path, rel: str) -> Path:
    raw = str(rel or ".").strip() or "."
    candidate = Path(raw) if Path(raw).is_absolute() else (work / raw)
    resolved = candidate.resolve()
    if resolved != work and work not in resolved.parents:
        raise ValueError(f"Path '{rel}' is outside the active workspace")
    return resolved


def _run_ws_sync(name: str, args: dict, work: Path, mode: str) -> str:
    if mode == "readonly" and name not in WORKSPACE_READONLY_NAMES:
        raise ValueError(f"Tool '{name}' is disabled in read-only workspace mode")
    if name == "ws_list_dir":
        p = _confine_ws(work, str(args.get("path") or "."))
        if not p.is_dir():
            raise ValueError(f"Not a directory: {args.get('path')}")
        entries = sorted(e.name + ("/" if e.is_dir() else "") for e in p.iterdir() if e.name not in (".git", ".tqarena", "__pycache__"))
        return ("\n".join(entries[:150]) or "(empty directory)")[:WORKSPACE_MAX_OUT]
    if name == "ws_read_file":
        p = _confine_ws(work, str(args.get("path") or ""))
        if not p.is_file():
            raise ValueError(f"Not a file: {args.get('path')}")
        start = max(1, int(args.get("start_line") or 1))
        end = max(start, min(start + 200, int(args.get("end_line") or (start + 120))))
        lines = p.read_text(errors="replace").splitlines()
        sliced = lines[start - 1 : min(end, len(lines))]
        body = "\n".join(f"{i}: {ln}" for i, ln in enumerate(sliced, start=start))
        return (body or "(empty file)")[:WORKSPACE_MAX_OUT]
    if name == "ws_grep":
        pat = str(args.get("pattern") or "")
        if not pat or len(pat) > 512:
            raise ValueError("Invalid grep pattern")
        target = _confine_ws(work, str(args.get("path") or "."))
        res = subprocess.run(
            ["grep", "-rn", "-E", "--exclude-dir=.git", "--exclude-dir=.tqarena", "--exclude-dir=__pycache__", "--exclude-dir=.venv", "-m", "50", pat, str(target)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return (res.stdout or "(no matches)")[:WORKSPACE_MAX_OUT]
    if name == "ws_write_file":
        p = _confine_ws(work, str(args.get("path") or ""))
        if ".git" in p.relative_to(work).parts:
            raise ValueError("Cannot write inside .git")
        content = str(args.get("content") or "")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return f"wrote {len(content)} characters to {p.relative_to(work)}"
    if name == "ws_run":
        cmd = str(args.get("command") or "").strip()
        if not cmd:
            raise ValueError("Empty command")
        env = scrub_subprocess_env(keep_git_auth=True)
        proc = subprocess.Popen(
            cmd,
            shell=True,
            cwd=work,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        try:
            out, _ = proc.communicate(timeout=45)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            out, _ = proc.communicate()
            out = (out or "") + "\n[killed after 45 s]"
        return f"exit {proc.returncode}\n{(out or '')[-WORKSPACE_MAX_OUT:]}"
    raise ValueError("Unknown workspace tool " + name)


async def run_workspace_tool(name: str, args: dict, workdir: Path, mode: str) -> str:
    return await asyncio.to_thread(_run_ws_sync, name, args, workdir, mode)
