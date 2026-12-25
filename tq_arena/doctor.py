"""`tqarena doctor`: looks at this installation and says what is wrong and how to repair it. It changes nothing."""
import argparse
import json
import shlex
import shutil
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .listen import HOOK_FILES, listener_copy
from .redact import redact_secrets
from .startup import running

OK, HINT, BAD = "ok", "hint", "problem"
APPS = {"claude_code": ("Claude Code", "claude"), "codex": ("Codex", "codex"), "antigravity": ("Antigravity", "agy")}


class _NoAuthRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            redirected.remove_header("Authorization")
        return redirected


_OPENER = urllib.request.build_opener(_NoAuthRedirect())


def fetch(url, key=None):
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + key} if key else {})
    opener = _OPENER if key else urllib.request.build_opener()
    with opener.open(request, timeout=5) as answer:
        return json.load(answer)


def why(exc):
    if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
        return "its certificate is not trusted here; set SSL_CERT_FILE to the file of your certificate authority"
    return redact_secrets(getattr(exc, "reason", exc) or type(exc).__name__)


def program(url):
    try:
        fetch(url + "/api/health")
        return OK, f"tqArena answers at {url}", ""
    except (OSError, ValueError) as exc:
        return BAD, f"tqArena does not answer at {url}: {why(exc)}", "Start it with tqarena, or give its address with --url."


def data(folder):
    if not folder.is_dir():
        return [(HINT, f"There is no data folder yet: {folder}", "It is made at the first start.")]
    rows = []
    if folder.stat().st_mode & 0o077 and sys.platform != "win32":
        rows.append((HINT, f"Other accounts of this computer may look into {folder}", f"chmod 700 {shlex.quote(str(folder))}"))
    free = shutil.disk_usage(folder).free / 2**30
    rows.append((OK, f"Data in {folder}, {free:.0f} GB free", "") if free >= 5 else
                (BAD, f"Only {free:.1f} GB free for {folder}", "Make room, or tqArena cannot save chats."))
    return rows


def models(vault, load_config, examples=()):
    if vault.configured and not vault.unlocked:
        return [(HINT, "The models are not checked: the settings are locked with your password", "Look at Settings > Connections in tqArena.")]
    engines = load_config().get("engines", [])
    if not engines:
        return [(BAD, "No model is connected", "Run tqarena setup.")]
    rows = []
    for engine in engines:
        try:
            fetch(engine["base_url"].rstrip("/") + "/models", engine.get("api_key"))
            rows.append((OK, f"Model {engine['name']} answers", ""))
        except (OSError, ValueError) as exc:
            if engine in examples:  # nobody connected it: it comes with every new configuration, and the page hides it too
                continue
            rows.append((HINT, f"Model {engine['name']} does not answer: {why(exc)}", f"Start its server ({engine['base_url']}), or remove it in Settings > Connections."))
    return rows or [(HINT, "No model is connected yet", "Open tqArena and connect one, or run tqarena setup.")]


def hook_commands(app, home):
    """The listener commands in the hooks of an app, each once."""
    path = home / HOOK_FILES[app]
    config = json.loads(path.read_text()) if path.exists() else {}
    found, todo = [], [config]
    while todo:
        value = todo.pop()
        if isinstance(value, dict):
            command = value.get("command")
            if isinstance(command, str) and "--key-file" in command and "--hook" in command and command not in found:
                found.append(command)
            todo += value.values()
        elif isinstance(value, list):
            todo += value
    return found


def agents(home):
    rows = []
    for app, (label, binary) in APPS.items():
        try:
            commands = hook_commands(app, home)
        except ValueError:
            rows.append((BAD, f"The settings file of {label} is damaged", f"Repair {home / HOOK_FILES[app]}. A copy from before the setup ends in .before-tqarena."))
            continue
        if not commands and shutil.which(binary):
            rows.append((HINT, f"{label} is on this computer, but does not hear tqArena", "To give it tasks: switch on Tasks and agents in Add-ins, then Tasks > Agents > Add an agent."))
        for command in commands:
            words = shlex.split(command)
            url, key = words[words.index("--url") + 1].rstrip("/"), Path(words[words.index("--key-file") + 1])
            name = f"{label} as @{key.stem}"
            again = f"Tasks > Agents > @{key.stem} > New connect line, then run that line here."
            try:
                fetch(url + "/agent/v1", key.read_text().strip())
                rows.append((OK, f"{name} hears tqArena at {url}", ""))
            except urllib.error.HTTPError as exc:
                rows.append((BAD, f"{name}: the board refuses its key ({exc.code})", again))
            except (OSError, ValueError) as exc:
                rows.append((BAD, f"{name} does not reach {url}: {why(exc)}", again if isinstance(exc, FileNotFoundError) else "Start tqArena there, or make a new connect line."))
    copy = listener_copy(home)
    if copy.exists() and copy.read_bytes() != Path(__file__).with_name("listen.py").read_bytes():
        rows.append((HINT, "The listener of your agents is from another version", "Run tqarena setup."))
    return rows


def backup(folder):
    """Copies that `docs/production.md` describes; only their age is known here."""
    newest = max((f.stat().st_mtime for f in folder.glob("*.tgz")), default=None) if folder else None
    if folder is None:
        return []
    if newest is None:
        return [(BAD, f"No backup in {folder}", "See Backup in docs/production.md.")]
    days = (time.time() - newest) / 86400
    return [(OK, f"Newest backup is {days:.0f} days old", "") if days < 3 else (BAD, f"Newest backup is {days:.0f} days old", f"Look why no new one arrives in {folder}.")]


def cli(server, argv):
    parser = argparse.ArgumentParser(prog="tqarena doctor", description=__doc__)
    parser.add_argument("--url", default=running(server.DATA) or "http://127.0.0.1:7860", help="address of tqArena (default: the one that runs on this data folder)")
    parser.add_argument("--backups", type=Path, help="folder with your backup files (*.tgz), to check their age")
    args = parser.parse_args(argv)
    rows = [program(args.url.rstrip("/")), *data(server.DATA), *models(server.vault, server.load_config, server.DEFAULT_CONFIG["engines"]), *agents(Path.home()), *backup(args.backups)]
    for state, text, repair in rows:
        print(f"{state:>7}  {text}" + (f"\n         -> {repair}" if repair else ""))
    bad = sum(state == BAD for state, _, _ in rows)
    print("\nEverything important works." if not bad else f"\n{bad} {'problem' if bad == 1 else 'problems'} to repair.")
    return 1 if bad else 0
