"""Owner login, CSRF protection and configuration-vault lifecycle."""
import asyncio
import hmac
import ipaddress
import os
import time
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from .ops import is_open_path
from .vault import SESSION_SECONDS, VaultUnavailable

LOCAL_SUFFIXES = ('.localhost', '.local', '.internal', '.lan', '.home', '.home.arpa', '.test')
HOST_HELP = ('Without a sign-in, Arena answers only at localhost, an IP address or a local network name. '
             'Set TQ_ARENA_ALLOWED_HOSTS to add a name.')


def local_host(host):
    """True when a Host header can not be a public DNS name. Without a login, a page on evil.example whose name is
    re-pointed at 127.0.0.1 (DNS rebinding) is same-origin with Arena; its Host header still says evil.example."""
    try:
        name = (urlsplit('//' + (host or '')).hostname or '').rstrip('.')
    except ValueError:
        return False
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    allowed = {h.strip().lower() for h in os.environ.get('TQ_ARENA_ALLOWED_HOSTS', '').split(',') if h.strip()}
    return '.' not in name or name.endswith(LOCAL_SUFFIXES) or name in allowed


def same_site(origin, host, scheme='http'):
    """An Origin header names this server. An https page may write to a server that sees plain http: behind an HTTPS
    proxy that does not pass X-Forwarded-Proto, or that Arena does not trust (a published Docker port), they differ."""
    parts = urlsplit(origin)
    return parts.scheme in ('https', scheme) and parts.netloc.lower() == (host or '').lower()


class WebSocketAccess:
    def __init__(self, app, vault):
        self.app, self.vault = app, vault

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'websocket' and scope.get('path') == '/api/connectors/ws':
            await self.app(scope, receive, send)
            return
        if scope['type'] == 'websocket':
            headers = dict(scope.get('headers', []))
            origin = headers.get(b'origin', b'').decode()
            host = headers.get(b'host', b'').decode()
            scheme = 'https' if scope['scheme'] == 'wss' else 'http'
            cookie = SimpleCookie()
            try:
                cookie.load(headers.get(b'cookie', b'').decode())
            except Exception:
                pass
            token = cookie['arena_session'].value if 'arena_session' in cookie else None
            try:
                configured = self.vault.configured
            except VaultUnavailable:
                await send({'type': 'websocket.close', 'code': 4401})
                return
            if (origin and not same_site(origin, host, scheme)) or (not self.vault.session(token) if configured else not local_host(host)):
                await send({'type': 'websocket.close', 'code': 4401})
                return
            if configured:
                connection = asyncio.create_task(self.app(scope, receive, send))
                async def expiry():
                    while self.vault.session(token):
                        await asyncio.sleep(1)
                watcher = asyncio.create_task(expiry())
                try:
                    done, _ = await asyncio.wait({connection, watcher}, return_when=asyncio.FIRST_COMPLETED)
                    if watcher in done and not connection.done():
                        await send({'type': 'websocket.close', 'code': 4401})
                        connection.cancel()
                        await asyncio.gather(connection, return_exceptions=True)
                        return
                    await connection
                finally:
                    watcher.cancel()
                    if not connection.done():
                        connection.cancel()
                    await asyncio.gather(connection, watcher, return_exceptions=True)
                return
        await self.app(scope, receive, send)


def session_response(req, token, csrf):
    response = JSONResponse({"ok": True, "csrf": csrf})
    response.set_cookie("arena_session", token, max_age=SESSION_SECONDS, httponly=True, samesite="strict",
                        secure=req.url.scheme == "https" or req.headers.get("origin", "").startswith("https://"))
    return response


def install_auth(app, vault, default_config, pool, load_config, busy, team_manager=None):
    from .local_owner import host_routes  # it needs this module
    host = host_routes(team_manager.s) if team_manager else []
    login_failures = {}
    auth_slots = asyncio.Semaphore(2)
    app.add_middleware(WebSocketAccess, vault=vault)

    @app.middleware("http")
    async def vault_access(req, call_next):
        path = req.url.path
        if req.method not in ("GET", "HEAD", "OPTIONS"):
            origin = req.headers.get("origin")
            if origin and not same_site(origin, req.headers.get("host"), req.url.scheme):
                return JSONResponse({"detail": "Cross-origin writes are not allowed"}, status_code=403)
        public = path in ("/", "/loom", "/notebook", "/ops/calendar", "/api/health", "/api/auth/status", "/api/auth/login", "/api/auth/setup") or path.startswith("/static/")
        if path in ('/mock/v1/chat/completions', '/mock/v1/embeddings') and os.environ.get('TQ_ARENA_TEST_MODE') == '1':
            public = True
        if path.startswith('/v1/'):
            public = True  # Provider endpoints enforce scoped bearer authentication.
        if path.startswith('/agent/'):
            public = True  # Loom agent endpoints enforce agent-key bearer authentication (loom.Loom.principal).
        if path == '/node/v1/poll':
            public = True  # The node lease endpoint authenticates a machine-scoped credential over HTTPS.
        if is_open_path(path):
            public = True  # Ops board CLIs (slot, task) carry no login; opt-in via TQ_ARENA_OPS_OPEN=1.
        try:
            configured = vault.configured
        except VaultUnavailable as exc:
            return JSONResponse({"detail": str(exc)}, status_code=503)
        if not configured and path != "/api/health" and not local_host(req.headers.get("host")):
            return JSONResponse({"detail": HOST_HELP}, status_code=403)
        if configured and not public:
            session = vault.session(req.cookies.get("arena_session"))
            if not session:
                return JSONResponse({"detail": "Credential vault is locked; sign in"}, status_code=401)
            if req.method not in ("GET", "HEAD", "OPTIONS") and not hmac.compare_digest(req.headers.get("x-arena-csrf", "").encode(), session["csrf"].encode()):
                return JSONResponse({"detail": "Invalid CSRF token"}, status_code=403)
        response = await call_next(req)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'SAMEORIGIN'
        if path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
        return response


    @app.get("/api/auth/status")
    async def auth_status(req: Request):
        configured = vault.configured
        session = vault.session(req.cookies.get("arena_session")) if configured else None
        user=team_manager.user(session['team_user']) if session and session.get('team_user') and team_manager else None
        return {"configured": configured, "credentials_require_vault": os.environ.get("TQ_ARENA_TEST_MODE") != "1", "authenticated": bool(session), "username": user['username'] if user else vault.envelope().get("username", ""), "role":user['role'] if user else 'owner', "user_id":user['id'] if user else 'owner', "max_tokens":user.get('max_tokens',2048) if user else None, "csrf": session["csrf"] if session else None}


    @app.post("/api/auth/setup", dependencies=host)
    async def auth_setup(req: Request):
        if busy():
            raise HTTPException(409, "Finish or stop active runs before vault setup")
        try:
            body = await req.json()
        except ValueError as exc:
            raise HTTPException(422, 'Expected valid JSON') from exc
        if not isinstance(body, dict):
            raise HTTPException(422, "Username and password are required")
        try:
            if auth_slots.locked():
                raise HTTPException(429, 'Authentication is busy; retry shortly')
            async with auth_slots:
                token, csrf = await asyncio.to_thread(vault.setup, body.get("username"), body.get("password"), default_config)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        await pool.sync(load_config().get("mcp_servers", []))
        return session_response(req, token, csrf)


    @app.post("/api/auth/login")
    async def auth_login(req: Request):
        client = req.client.host if req.client else "unknown"
        now = time.monotonic()
        for host in list(login_failures):
            if login_failures[host][1] <= now:
                login_failures.pop(host)
        count, until = login_failures.get(client, (0, now + 60))
        if count >= 20 or len(login_failures) >= 1024:
            raise HTTPException(429, "Too many login attempts; retry in a minute")
        try:
            body = await req.json()
        except ValueError as exc:
            raise HTTPException(422, 'Expected valid JSON') from exc
        if not isinstance(body, dict):
            raise HTTPException(422, "Username and password are required")
        target=client+'\0'+str(body.get('username','')).casefold()[:80]
        target_count,target_until=login_failures.get(target,(0,now+60))
        if target_count>=5:raise HTTPException(429,'Too many login attempts; retry in a minute')
        try:
            if auth_slots.locked():
                raise HTTPException(429, 'Authentication is busy; retry shortly')
            async with auth_slots:
                is_member=bool(team_manager and isinstance(body.get('username'),str) and body['username'].casefold()!=vault.envelope().get('username','').casefold())
                if is_member:
                    token,csrf=await team_manager.login(body.get('username'),body.get('password'))
                else:
                    token, csrf = await asyncio.to_thread(vault.login, body.get("username"), body.get("password"))
                if team_manager:
                    factor=team_manager.s.mfa_manager
                    identity=vault.session(token).get('team_user') or 'owner'
                    try:factor.verify(identity,body.get('code'))
                    except Exception as exc:
                        vault.revoke_session(token)
                        if isinstance(exc,HTTPException):raise
                        raise ValueError('Invalid verification code') from exc
        except ValueError as exc:
            login_failures[client] = (count + 1, until)
            login_failures[target] = (target_count + 1, target_until)
            raise HTTPException(401, "Invalid username or password") from exc
        login_failures.pop(target, None)
        if not is_member:
            if team_manager:vault.set_service_unlock(any(not u['disabled'] for u in team_manager.raw().control_list('team_users',1000)))
            await pool.sync(load_config().get("mcp_servers", []))
        return session_response(req, token, csrf)


    @app.post("/api/auth/lock", dependencies=host)
    async def auth_lock():
        if busy():
            raise HTTPException(409, "Finish or stop active runs before locking")
        await pool.close_all()
        vault.lock()
        response = JSONResponse({"ok": True})
        response.delete_cookie("arena_session")
        return response
