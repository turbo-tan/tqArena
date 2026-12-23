"""Unattended local setup against an actual HTTP model fixture."""

from contextlib import contextmanager
import json
import os
import subprocess
import sys
import time

import httpx

import pytest
from playwright.sync_api import expect

from conftest import ROOT, free_port


def cli_args(data, *args):
    env = {**os.environ, "TQ_ARENA_DATA_DIR": str(data), "TQ_ARENA_TEST_MODE": "0",
           "TQ_ARENA_CODEX_BIN": "/nonexistent/tqarena-codex", "PYTHONPATH": str(ROOT)}
    return [sys.executable, "-m", "tq_arena.server", "setup", "--auto", "--no-open", *args], env


def setup_command(data, *args):
    command, env = cli_args(data, *args)
    return subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=20)


def test_unattended_setup_is_idempotent(tmp_path, engine):
    config = tmp_path / "config.json"
    lookup = setup_command(tmp_path, "--endpoint", engine.url, "--model", "fixture-vision")
    assert lookup.returncode == 0, lookup.stderr
    assert "Default model: fixture-vision" in lookup.stdout
    before = json.loads(config.read_text())
    assert before["startup_model"]["model"] == "fixture-vision"
    assert before["startup_model"]["engine_id"] == next(
        item["id"] for item in before["engines"] if item["base_url"] == engine.url)
    next_run = setup_command(tmp_path, "--endpoint", engine.url)
    assert next_run.returncode == 0, next_run.stderr
    assert json.loads(config.read_text()) == before
    assert not engine.requests


def test_unattended_setup_refuses_remote_endpoints_and_missing_models(tmp_path, engine):
    unsafe = setup_command(tmp_path, "--endpoint", "https://example.org/v1")
    assert unsafe.returncode == 2
    assert "Use a local HTTP(S) model endpoint" in unsafe.stderr
    missing = setup_command(tmp_path, "--endpoint", engine.url, "--model", "missing")
    assert missing.returncode == 1
    assert "No matching local chat model" in missing.stderr
    assert not (tmp_path / "config.json").exists()
    assert not engine.requests


def test_unattended_setup_keeps_vault_encrypted(tmp_path, engine):
    from tq_arena.vault import CredentialVault

    path = tmp_path / "config.json"
    vault = CredentialVault(path)
    vault.setup("fixture-owner", "unattended-test-password", {"engines": []})
    original = path.read_bytes()
    refused = setup_command(tmp_path, "--endpoint", engine.url)
    assert refused.returncode == 2
    assert path.read_bytes() == original
    secret = tmp_path / "unlock"
    secret.write_text("fixture-owner\nunattended-test-password\n")
    secret.chmod(0o600)
    selected = setup_command(tmp_path, "--endpoint", engine.url, "--unlock-file", str(secret))
    assert selected.returncode == 0, selected.stderr
    assert "unattended-test-password" not in selected.stdout + selected.stderr
    assert json.loads(path.read_text())["_arena_vault"] == 1
    assert "fixture-model" not in path.read_text()
    vault.login("fixture-owner", "unattended-test-password")
    assert vault.load({})["startup_model"]["model"] == "fixture-model"
    assert not engine.requests


@contextmanager
def serve_cli(tmp_path, *args):
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    command, env = cli_args(tmp_path, "--port", str(port), "--serve", *args)
    log_path = tmp_path / "unattended.log"
    with log_path.open("w") as log:
        process = subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT)
    try:
        with httpx.Client(base_url=url, timeout=2, trust_env=False) as client:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                assert process.poll() is None, log_path.read_text()
                try:
                    if client.get("/api/health").is_success:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(.05)
            else:
                pytest.fail(log_path.read_text())
            yield url, client
    finally:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_auto_setup_serve_requires_normal_login_with_a_vault(tmp_path, engine):
    from tq_arena.vault import CredentialVault

    password = "unattended-startup-test-password"
    CredentialVault(tmp_path / "config.json").setup("owner", password, {"engines": []})
    credentials = tmp_path / "unlock"
    credentials.write_text(f"owner\n{password}\n")
    credentials.chmod(0o600)
    with serve_cli(tmp_path, "--endpoint", engine.url, "--unlock-file", str(credentials)) as (_, client):
        assert client.get("/api/auth/status").json()["authenticated"] is False
        assert client.get("/api/config").status_code == 401
        assert client.post("/api/auth/login", json={"username": "owner", "password": password}).is_success
        assert client.get("/api/config").json()["startup_model"]["model"] == "fixture-model"
    assert not engine.requests


@pytest.mark.e2e
@pytest.mark.critical
@pytest.mark.parametrize("width", [390, 1280])
def test_clean_auto_setup_opens_directly_in_chat(browser, tmp_path, engine, width):
    with serve_cli(tmp_path, "--endpoint", engine.url, "--model", "fixture-vision") as (url, _):
        context = browser.new_context(viewport={"width": width, "height": 844})
        try:
            page = context.new_page()
            page.goto(url)
            expect(page.locator("#composerModel")).to_have_text("fixture-vision")
            expect(page.locator("#discoveryDialog")).to_be_hidden()
            expect(page.locator(".onboarding")).to_have_count(0)
            assert not engine.requests
            page.get_by_role("textbox", name="Message", exact=True).fill("Unattended setup is ready.")
            page.get_by_role("textbox", name="Message", exact=True).press("Enter")
            expect(page.locator(".msg.asst .md")).to_contain_text("Unattended setup is ready.")
            assert len(engine.requests) == 1
            assert engine.requests[0]["body"]["model"] == "fixture-vision"
            page.reload()
            expect(page.locator(".msg.asst .md")).to_contain_text("Unattended setup is ready.")
        finally:
            context.close()
