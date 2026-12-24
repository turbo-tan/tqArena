"""Sign-in free mode for a single owner on a trusted machine or LAN (tqarena --no-login).

The credential vault stays encrypted on disk. At start-up the owner's username and password are read from a private file
(chmod 600, outside the repository) and the vault is unlocked once; every request that brings no valid session of its own
then carries the owner's session, so the browser never shows the sign-in page. Writes keep the cross-origin guard: a write
whose Origin is another site is refused before it reaches the app, and only local host names get the owner session (see
auth.local_host), so a page on the internet cannot drive Arena.
"""
import os
import stat
import threading
from http.cookies import SimpleCookie
from pathlib import Path

from fastapi import Depends, HTTPException
from starlette.requests import HTTPConnection

from .auth import local_host, same_site
from .vault import VaultUnavailable

DEFAULT_UNLOCK_FILE = Path("~/.config/tq-arena/unlock").expanduser()


def read_unlock_file(path):
    """(username, password) from a file holding two lines; refuses a file other users can read."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise ValueError(f"{path} not found: put the Arena username on line 1 and the password on line 2 (chmod 600)")
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise ValueError(f"{path} is readable by other users: chmod 600 {path}")
    lines = path.read_text().splitlines()
    if len(lines) < 2 or not lines[0].strip() or not lines[1]:
        raise ValueError(f"{path}: line 1 is the username, line 2 the password")
    return lines[0].strip(), lines[1]


class LocalOwner:
    """Outermost ASGI layer: attach the owner's session (cookie + CSRF header) to requests that have none."""

    def __init__(self, app, vault, username, password):
        self.app, self.vault, self.username, self.password = app, vault, username, password
        self.lock = threading.Lock()
        self.token = self.csrf = None
        self._renew()

    def _renew(self):
        with self.lock:
            session = self.vault.session(self.token) if self.token else None
            if session:
                return self.token, session["csrf"]
            self.token, self.csrf = self.vault.login(self.username, self.password)
            return self.token, self.csrf

    async def __call__(self, scope, receive, send):
        try:
            configured = self.vault.configured
        except VaultUnavailable:
            configured = False  # the app's own checks refuse the request
        if scope["type"] not in ("http", "websocket") or not configured:
            await self.app(scope, receive, send)
            return
        headers = list(scope.get("headers", []))
        raw = dict(headers).get(b"cookie", b"").decode()
        cookie = SimpleCookie()
        try:
            cookie.load(raw)
        except Exception:
            pass
        own = cookie["arena_session"].value if "arena_session" in cookie else None
        if own and self.vault.session(own):
            await self.app(scope, receive, send)
            return
        origin = dict(headers).get(b"origin", b"").decode()
        host = dict(headers).get(b"host", b"").decode()
        if (origin and not same_site(origin, host, {"wss": "https"}.get(scope["scheme"], scope["scheme"]))) or not local_host(host):
            await self.app(scope, receive, send)  # no owner session: the app's own checks refuse it
            return
        token, csrf = self._renew()
        jar = "; ".join(p for p in (raw, "arena_session=" + token) if p)
        headers = [(k, v) for k, v in headers if k not in (b"cookie", b"x-arena-csrf")]
        headers += [(b"cookie", jar.encode()), (b"x-arena-csrf", csrf.encode())]
        # marked so features that execute code on the host (notebooks) can tell a synthesized owner from a signed-in one
        await self.app(dict(scope, headers=headers, **{"tq_arena.local_owner": True}), receive, send)


def enable(app, vault, unlock_file=None):
    """Wrap the app; returns the username unlocked. Raises ValueError with what to fix."""
    username, password = read_unlock_file(unlock_file or os.environ.get("TQ_ARENA_UNLOCK_FILE") or DEFAULT_UNLOCK_FILE)
    if not vault.configured:
        raise ValueError("No credential vault: --no-login is only for a vault-protected Arena (start without it instead)")
    vault.login(username, password)  # fails fast on a wrong password
    vault.set_service_unlock(True)
    app.add_middleware(LocalOwner, vault=vault, username=username, password=password)
    return username


LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def is_loopback(host):
    host = (host or "").strip().lower()
    if host.startswith("["):
        host = host[1:].split("]")[0]
    elif host.count(":") == 1:
        host = host.split(":")[0]
    return host in LOOPBACK


def host_owner(server, refusal, team_refusal=None, remote_env=None):
    """A route guard for what acts on this computer: never for team accounts; without a sign-in (no vault, or the owner
    session that --no-login adds) only from this machine. remote_env names a variable that opens --no-login to the LAN."""
    def check(req: HTTPConnection):
        if server.team_manager.current_user():
            raise HTTPException(403, team_refusal or refusal)
        synthesized = req.scope.get("tq_arena.local_owner") and not (remote_env and os.environ.get(remote_env) == "1")
        if not server.vault.configured or synthesized:
            client = req.client.host if req.client else ""
            if not is_loopback(client) or not is_loopback(req.headers.get("host", "")):
                # with a password the page can offer the sign-in; a browser that signed in is served from everywhere
                raise HTTPException(403, refusal, headers={"X-Arena-Sign-In": "1"} if server.vault.configured else None)
    check.host_owner = True  # tests/test_public_security.py looks for it on every route
    return check


ON_THIS_COMPUTER = ("Sign in as the owner to change settings or run things from this computer. "
                    "No password yet? Open tqArena at localhost on the computer where it runs.")


def host_routes(server, team_refusal="Owner permission required"):
    """dependencies= of a route or router that changes the settings, hands out keys, or reads and runs things on this computer."""
    return [Depends(host_owner(server, ON_THIS_COMPUTER, team_refusal))]
