"""Security regressions: secrets, child process environment, loopback addresses, redirects, downloads."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import threading
import pytest

from tq_arena import agent_tools, changes, claude_provider, codex_provider, doctor, local_owner, memory_providers, redact, tools
from tq_arena.server import engine_error_text


def test_secret_redaction_covers_compounds_urls_and_tokens():
    sample = (
        "https://alice:topsecret@api.example.com/v1?api_key=abc123&token=tqa_secret#frag "
        "Authorization: Bearer tok_val client_secret=csec refresh_token=rtok "
        '{"access_token":"atok","max_tokens":4096} sk-ant-api03-AbCd_EfGhIjKlMnOpQr '
        "ghp_AbCdEfGhIj123456 tqa_abcdefghijklmnopqrstuvwxyz tqan_abcdefghijklmnopqrstuvwxyz"
    )
    cleaned = redact.redact_secrets(sample)
    for leaked in (
        "topsecret",
        "abc123",
        "tqa_secret",
        "tok_val",
        "csec",
        "rtok",
        "atok",
        "AbCd_EfGhIjKlMnOpQr",
        "ghp_AbCdEfGhIj123456",
        "tqa_abcdefghijklmnopqrstuvwxyz",
        "tqan_abcdefghijklmnopqrstuvwxyz",
    ):
        assert leaked not in cleaned, leaked
    assert "max_tokens" in cleaned and "4096" in cleaned

    err = engine_error_text(
        {"id": "e1", "name": "Eng", "api_key": "inline-secret-key"},
        400,
        b'{"error":"bad inline-secret-key and client_secret=secret2 https://u:p@x.test/p?key=k123"}',
    )
    assert "inline-secret-key" not in err and "[key]" in err
    assert "secret2" not in err and "k123" not in err and "u:p@" not in err


def test_subprocess_env_scrubbing_drops_arena_unlock_and_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("TQ_ARENA_UNLOCK_FILE", "/tmp/owner-unlock")
    monkeypatch.setenv("TQ_ARENA_TOKEN", "secret-arena-tok")
    monkeypatch.setenv("TQ_AGENTD_TOKEN", "secret-agentd-tok")
    monkeypatch.setenv("MY_CUSTOM_CREDENTIAL", "cred-val")
    monkeypatch.setenv("api_key", "lower-key")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-env")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_keep_for_user_cli")
    monkeypatch.setenv("GH_TOKEN", "gho_keep_for_user_cli")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/ssh-agent.sock")
    monkeypatch.setenv("SAFE_FLAG", "yes")

    # Claude & Codex keep SSH_AUTH_SOCK but leave out API/GitHub tokens & Arena secrets
    claude_env = claude_provider.own_login()
    codex_env = redact.scrub_subprocess_env()
    for env in (claude_env, codex_env):
        assert env.get("SSH_AUTH_SOCK") == "/tmp/ssh-agent.sock"
        assert env.get("SAFE_FLAG") == "yes"
        for hidden in ("TQ_ARENA_UNLOCK_FILE", "TQ_ARENA_TOKEN", "TQ_AGENTD_TOKEN", "MY_CUSTOM_CREDENTIAL", "api_key", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GITHUB_TOKEN", "GH_TOKEN"):
            assert hidden not in env, hidden

    # Workspace commands & changes keep SSH_AUTH_SOCK + GH_TOKEN/GITHUB_TOKEN while still stripping Arena/model secrets
    git_env = redact.scrub_subprocess_env(keep_git_auth=True)
    assert git_env.get("SSH_AUTH_SOCK") == "/tmp/ssh-agent.sock"
    assert git_env.get("GITHUB_TOKEN") == "ghp_keep_for_user_cli"
    assert git_env.get("GH_TOKEN") == "gho_keep_for_user_cli"
    for hidden in ("TQ_ARENA_UNLOCK_FILE", "TQ_AGENTD_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        assert hidden not in git_env, hidden

    # ws_run hides TQ_ARENA_UNLOCK_FILE & TQ_AGENTD_TOKEN while preserving SSH_AUTH_SOCK & GITHUB_TOKEN
    out = asyncio.run(
        agent_tools.run_workspace_tool(
            "ws_run",
            {"command": "python3 -c 'import os; print(os.environ.get(\"TQ_ARENA_UNLOCK_FILE\",\"NONE\"), os.environ.get(\"OPENAI_API_KEY\",\"NONE\"), os.environ.get(\"SSH_AUTH_SOCK\",\"NONE\"), os.environ.get(\"GITHUB_TOKEN\",\"NONE\"), os.environ.get(\"SAFE_FLAG\",\"NONE\"))'"},
            tmp_path,
            "edit",
        )
    )
    assert "NONE NONE /tmp/ssh-agent.sock ghp_keep_for_user_cli yes" in out


def test_codex_models_with_shell_openai_key_explains_or_uses_saved_login(monkeypatch):
    from contextlib import asynccontextmanager

    monkeypatch.setenv("OPENAI_API_KEY", "sk-shell-only-key")

    class FakeRPC:
        def __init__(self, account):
            self.account = account

        async def request(self, method, params):
            if method == "account/read":
                return {"account": self.account}
            if method == "model/list":
                return {"data": [{"model": "gpt-5-codex", "inputModalities": ["text"]}], "nextCursor": None}
            return {}

    @asynccontextmanager
    async def no_saved_login(executable=None):
        assert "OPENAI_API_KEY" not in redact.scrub_subprocess_env()
        yield FakeRPC(None), "/tmp/cwd"

    monkeypatch.setattr(codex_provider, "app_server", no_saved_login)
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        asyncio.run(codex_provider.CodexAdapter().models(None, {}))

    @asynccontextmanager
    async def saved_login(executable=None):
        assert "OPENAI_API_KEY" not in redact.scrub_subprocess_env()
        assert redact.scrub_subprocess_env().get("SSH_AUTH_SOCK") == os.environ.get("SSH_AUTH_SOCK")
        yield FakeRPC({"email": "saved@example.com"}), "/tmp/cwd"

    monkeypatch.setattr(codex_provider, "app_server", saved_login)
    res = asyncio.run(codex_provider.CodexAdapter().models(None, {}))
    assert res["data"][0]["id"] == "gpt-5-codex"


def test_ipv6_and_ipv4_mapped_loopback_canonicalization(monkeypatch):
    monkeypatch.delenv("TQ_ARENA_TEST_MODE", raising=False)
    for addr in ("127.0.0.1:7860", "127.0.0.2", "::1", "[0:0:0:0:0:0:0:1]:7860", "[::ffff:127.0.0.1]:7860", "localhost."):
        assert local_owner.is_loopback(addr), addr
    for remote in ("192.168.1.5:7860", "[::ffff:192.168.1.5]:7860", "evil.example", ""):
        assert not local_owner.is_loopback(remote), remote

    assert agent_tools.allowed_engine({"kind": "tqllm", "base_url": "http://[::ffff:127.0.0.1]:8086/v1"}, "m")
    assert agent_tools.allowed_engine({"kind": "tqllm", "base_url": "http://[::ffff:192.168.1.5]:8086/v1"}, "m")
    assert not agent_tools.allowed_engine({"kind": "tqllm", "base_url": "http://[::ffff:8.8.8.8]:8086/v1"}, "m")
    assert not agent_tools.allowed_engine({"kind": "openai", "base_url": "http://[::ffff:127.0.0.1]:8086/v1"}, "m")

    cfg = memory_providers.validate({"provider": "hindsight", "url": "http://[::ffff:127.0.0.1]:18888", "project_sync": True})
    assert cfg["project_sync"] is True
    with pytest.raises(ValueError):
        memory_providers.validate({"provider": "hindsight", "url": "http://[::ffff:8.8.8.8]:18888", "project_sync": True})


def test_workspace_write_rejects_escaping_dangling_and_nested_symlinks(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "link-dir").symlink_to(outside)
    (ws / "dangling").symlink_to(outside / "pwn.txt")

    for target in ("link-dir/a/b/file.txt", "dangling", "../escape.txt", ".git/hooks/pre-commit"):
        with pytest.raises(ValueError):
            asyncio.run(agent_tools.run_workspace_tool("ws_write_file", {"path": target, "content": "bad"}, ws, "edit"))
    assert not (outside / "a").exists() and not (outside / "pwn.txt").exists()


def test_doctor_and_tavily_do_not_forward_credentials_across_redirects():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", "/target")
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        res = doctor.fetch(f"http://127.0.0.1:{srv.server_port}/start", key="secret-bearer")
        assert res == {"ok": True}
        assert seen == [("/start", "Bearer secret-bearer"), ("/target", None)]
    finally:
        srv.shutdown()

    # Tavily POST does not follow 307 redirects carrying its JSON api_key
    seen_post = []

    class PostHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen_post.append(self.path.split("?", 1)[0])
            self.send_response(307)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/evil")
            self.end_headers()

        def log_message(self, *args):
            pass

    srv2 = ThreadingHTTPServer(("127.0.0.1", 0), PostHandler)
    t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
    t2.start()
    try:
        with pytest.raises(Exception):
            asyncio.run(tools.web_search("q", 1, {"provider": "searxng", "url": f"http://127.0.0.1:{srv2.server_port}"}))
        assert seen_post == ["/search"]
    finally:
        srv2.shutdown()


def test_attachment_responses_include_sandbox_csp(arena):
    import httpx
    with httpx.Client(base_url=arena.url, timeout=30) as c:
        up = c.post("/api/attachments", files={"files": ("note.txt", b"hello", "text/plain")})
        assert up.status_code == 200, up.text
        url = up.json()["attachments"][0]["url"]
        got = c.get(url)
        assert got.status_code == 200
        assert got.headers.get("x-content-type-options") == "nosniff"
        assert "sandbox" in (got.headers.get("content-security-policy") or "")
