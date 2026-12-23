"""--no-login: a vault-protected Arena on a trusted machine opens without the sign-in page; other sites still cannot write."""
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from conftest import ROOT, free_port
from tq_arena.local_owner import read_unlock_file
from tq_arena.vault import CredentialVault as Vault

USER, PASSWORD = 'owner', 'correct horse battery staple'


def test_unlock_file_rules(tmp_path):
    f = tmp_path / 'unlock'
    with pytest.raises(ValueError, match='not found'):
        read_unlock_file(f)
    f.write_text(f'{USER}\n{PASSWORD}\n')
    f.chmod(0o644)
    with pytest.raises(ValueError, match='chmod 600'):
        read_unlock_file(f)
    f.chmod(0o600)
    assert read_unlock_file(f) == (USER, PASSWORD)
    f.write_text(USER + '\n')
    with pytest.raises(ValueError, match='line 2'):
        read_unlock_file(f)


def start(data, unlock, *extra):
    port = free_port()
    python = os.environ.get('ARENA_TEST_PYTHON', str(ROOT / '.venv/bin/python'))
    if not Path(python).exists():
        python = sys.executable
    env = {**os.environ, 'TQ_ARENA_DATA_DIR': str(data), 'TQ_ARENA_TEST_MODE': '0', 'PYTHONPATH': str(ROOT)}
    log = (data / 'arena.log').open('ab')
    proc = subprocess.Popen([python, '-m', 'tq_arena.server', '--port', str(port), '--unlock-file', str(unlock), *extra],
                            cwd=ROOT, env=env, stdout=log, stderr=log)
    url = f'http://127.0.0.1:{port}'
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return proc, url
        try:
            if httpx.get(url + '/api/health', timeout=.3).status_code == 200:
                return proc, url
        except httpx.HTTPError:
            pass
        time.sleep(.05)
    proc.kill()
    raise RuntimeError((data / 'arena.log').read_text())


def stop(proc):
    proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        proc.kill()


def test_no_login_opens_without_sign_in(tmp_path):
    data = tmp_path / 'data'; data.mkdir()
    Vault(data / 'config.json').setup(USER, PASSWORD, {'engines': []})
    unlock = tmp_path / 'unlock'; unlock.write_text(f'{USER}\n{PASSWORD}\n'); unlock.chmod(0o600)

    proc, url = start(data, unlock)  # without --no-login the vault asks for a sign-in (the old behaviour)
    try:
        status = httpx.get(url + '/api/auth/status').json()
        assert status['configured'] and not status['authenticated']
        assert httpx.get(url + '/api/config').status_code == 401
    finally:
        stop(proc)

    proc, url = start(data, unlock, '--no-login')
    try:
        status = httpx.get(url + '/api/auth/status').json()
        assert status['configured'] and status['authenticated'], status
        assert httpx.get(url + '/api/config').status_code == 200
        own = httpx.put(url + '/api/documents/settings', json={'profile': 'general'}, headers={'origin': url})
        assert own.status_code == 200 and own.json()['profile'] == 'general', own.text
        foreign = httpx.put(url + '/api/documents/settings', json={'profile': 'finance'}, headers={'origin': 'https://evil.example'})
        assert foreign.status_code in (401, 403), foreign.text
        assert httpx.get(url + '/api/documents/settings').json()['profile'] == 'general'
    finally:
        stop(proc)

    unlock.write_text(f'{USER}\nwrong password\n'); unlock.chmod(0o600)
    proc, url = start(data, unlock, '--no-login')
    try:
        assert proc.wait(timeout=20) != 0, 'a wrong password must stop the start-up'
        assert 'Invalid username or password' in (data / 'arena.log').read_text()
    finally:
        if proc.poll() is None:
            stop(proc)
