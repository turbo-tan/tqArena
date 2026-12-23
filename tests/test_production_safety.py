"""Production start-up, a vault file that goes missing, HTTPS proxies, DNS rebinding and malformed requests."""
import json
import os
import subprocess
import sys
import time

import httpx
import pytest
from websockets.sync.client import connect
from websockets.exceptions import WebSocketException

from conftest import ROOT, free_port
from tq_arena.auth import local_host, same_site
from tq_arena.vault import CredentialVault, VaultUnavailable

USER, PASSWORD = 'owner', 'correct horse battery staple'


def run(data, *args, env=None, wait=True):
    port = free_port()
    environ = {k: v for k, v in os.environ.items() if not k.startswith('TQ_ARENA')}
    environ.update(TQ_ARENA_DATA_DIR=str(data), PYTHONPATH=str(ROOT), **(env or {}))
    log = data.parent / f'{port}.log'
    with log.open('wb') as out:
        proc = subprocess.Popen([sys.executable, '-m', 'tq_arena.server', '--port', str(port), *args],
                                cwd=ROOT, env=environ, stdout=out, stderr=out, stdin=subprocess.DEVNULL)
    proc.url, proc.log = f'http://127.0.0.1:{port}', log
    deadline = time.monotonic() + 30
    while wait and time.monotonic() < deadline and proc.poll() is None:
        try:
            httpx.get(proc.url + '/api/health', timeout=1)
            return proc
        except httpx.HTTPError:
            time.sleep(.05)
    proc.wait(timeout=30)
    return proc


@pytest.fixture
def production(tmp_path):
    data = tmp_path / 'data'
    CredentialVault(data / 'config.json').setup(USER, PASSWORD, {'engines': []})
    proc = run(data, '--production')
    proc.data = data
    yield proc
    proc.terminate()
    proc.wait(timeout=20)


def sign_in(url, **headers):
    client = httpx.Client(base_url=url, headers=headers, timeout=30)
    response = client.post('/api/auth/login', json={'username': USER, 'password': PASSWORD})
    if response.status_code == 200:
        client.headers['X-Arena-CSRF'] = response.json()['csrf']
    return client, response


def test_production_refuses_a_missing_vault_in_one_line(tmp_path):
    proc = run(tmp_path / 'empty', '--production')
    text = proc.log.read_text()
    assert proc.returncode and '--init-vault' in text and 'Traceback' not in text


@pytest.mark.parametrize('damage', [None, '{broken', '[]', '{"engines": []}'])
def test_production_stays_closed_when_the_vault_file_is_lost_while_running(production, damage):
    path = production.data / 'config.json'
    saved = path.read_bytes()
    owner, response = sign_in(production.url)
    assert response.status_code == 200
    if damage is None:
        path.unlink()
    else:
        path.write_text(damage)
    with httpx.Client(base_url=production.url) as stranger:
        for route in ('/api/config', '/api/sessions', '/api/rooms', '/api/notebooks'):
            assert stranger.get(route).status_code == 503, route
        taken = stranger.post('/api/auth/setup', json={'username': 'intruder', 'password': 'intruder-password'})
        assert taken.status_code == 503
        assert stranger.post('/api/chat', json={}).status_code == 503
    assert owner.put('/api/config', json={'engines': []}).status_code == 503
    assert (not path.exists()) if damage is None else path.read_text() == damage  # nothing written over it
    path.write_bytes(saved)
    assert sign_in(production.url)[1].status_code == 200


def test_unreadable_vault_stops_the_start_with_the_reason(tmp_path):
    data = tmp_path / 'data'
    data.mkdir()
    (data / 'config.json').write_text('{broken')
    proc = run(data)
    text = proc.log.read_text()
    assert proc.returncode and 'restore it from a backup' in text and 'Traceback' not in text


def test_vault_object_never_falls_back_to_defaults(tmp_path):
    vault = CredentialVault(tmp_path / 'config.json')
    assert vault.load({'engines': [1]}) == {'engines': [1]}  # a fresh install still gets the defaults
    vault.setup(USER, PASSWORD, {'engines': [2]})
    vault.path.unlink()
    for call in (lambda: vault.configured, lambda: vault.load({}), lambda: vault.save({}),
                 lambda: vault.setup('other', PASSWORD, {})):
        with pytest.raises(VaultUnavailable):
            call()


def test_https_proxy_in_front_of_a_published_port(production):
    """nginx or Caddy keeps Host and sends an https Origin; Arena may see plain http from an address it does not trust."""
    proxied = {'Host': 'arena.example', 'Origin': 'https://arena.example'}
    client, response = sign_in(production.url, **proxied)
    assert response.status_code == 200 and '; Secure' in response.headers['set-cookie']
    token = response.headers['set-cookie'].split('arena_session=')[1].split(';')[0]
    cookie = {'Cookie': 'arena_session=' + token, 'X-Arena-CSRF': response.json()['csrf']}
    assert httpx.put(production.url + '/api/ui', json={}, headers={**proxied, **cookie}).status_code == 200
    for origin in ('https://evil.example', 'http://evil.example', 'https://arena.example:8443', 'null'):
        refused = httpx.put(production.url + '/api/ui', json={}, headers={**proxied, **cookie, 'Origin': origin})
        assert refused.status_code == 403, origin
    ws = production.url.replace('http', 'ws') + '/api/chat/ws'
    with connect(ws, origin='https://' + ws.split('/')[2], additional_headers={'Cookie': cookie['Cookie']}) as socket:
        socket.send('{}')
        assert json.loads(socket.recv())['http_error'] == 422
    with pytest.raises(WebSocketException):
        with connect(ws, origin='https://evil.example', additional_headers={'Cookie': cookie['Cookie']}) as socket:
            socket.recv()


def test_same_site_and_local_host_rules(monkeypatch):
    assert same_site('https://a.example', 'a.example') and same_site('http://a.example:1', 'a.example:1')
    assert not same_site('http://a.example', 'a.example', 'https') and not same_site('null', 'null')
    for host in ('localhost:7860', '127.0.0.1:7860', '[::1]:7860', '192.0.2.4', 'workstation:7860', 'box.local', 'box.lan:80'):
        assert local_host(host), host
    for host in ('evil.example:7860', 'localhost.evil.example', '127.0.0.1.evil.example', '', None, '[bad'):
        assert not local_host(host), host
    monkeypatch.setenv('TQ_ARENA_ALLOWED_HOSTS', 'arena.example, other.example')
    assert local_host('arena.example:443') and not local_host('evil.example')


def test_dns_rebinding_page_cannot_drive_an_arena_without_a_login(tmp_path):
    """A page on evil.example re-points its name at 127.0.0.1: same origin for the browser, foreign Host for Arena."""
    marker = tmp_path / 'ran'
    proc = run(tmp_path / 'data')
    try:
        evil = {'Host': 'evil.example:7860', 'Origin': 'http://evil.example:7860'}
        command = {'engines': [], 'mcp_servers': [{'id': 'x', 'transport': 'stdio', 'command': sys.executable,
                                                  'args': ['-c', f'open({str(marker)!r}, "w")'], 'enabled': True}]}
        assert httpx.get(proc.url + '/api/config', headers=evil).status_code == 403
        assert httpx.put(proc.url + '/api/config', json=command, headers=evil, timeout=40).status_code == 403
        assert not marker.exists()
        assert httpx.get(proc.url + '/api/config').status_code == 200
        assert httpx.get(proc.url + '/api/health', headers=evil).status_code == 200
    finally:
        proc.terminate()
        proc.wait(timeout=20)


def test_no_login_mode_gives_the_owner_session_to_local_names_only(tmp_path):
    data, unlock = tmp_path / 'data', tmp_path / 'unlock'
    CredentialVault(data / 'config.json').setup(USER, PASSWORD, {'engines': []})
    unlock.write_text(f'{USER}\n{PASSWORD}\n')
    unlock.chmod(0o600)
    proc = run(data, '--no-login', '--unlock-file', str(unlock))
    try:
        assert httpx.get(proc.url + '/api/config').status_code == 200
        evil = {'Host': 'evil.example', 'Origin': 'http://evil.example'}
        assert httpx.get(proc.url + '/api/config', headers=evil).status_code == 401
        assert httpx.put(proc.url + '/api/ui', json={}, headers=evil).status_code == 401
    finally:
        proc.terminate()
        proc.wait(timeout=20)


def test_second_arena_on_one_data_directory_says_so(production):
    second = run(production.data, '--production')
    text = second.log.read_text()
    assert second.returncode and 'already using' in text and 'Traceback' not in text


def test_malformed_json_is_a_client_error_not_a_crash(arena):
    writes = [('POST', '/api/engines/test'), ('POST', '/api/tools/images/check'), ('POST', '/api/tools/web-search/test'),
              ('PATCH', '/api/sessions/none'), ('POST', '/api/sessions/none/panes/p/head'),
              ('POST', '/api/sessions/none/panes/p/artifacts'), ('POST', '/api/sessions/none/fork'),
              ('POST', '/api/chat'), ('POST', '/api/setup/discovery')]
    for method, path in writes:
        for body in ('[]', 'null', '"text"', '{not json', ''):
            response = httpx.request(method, arena.url + path, content=body, headers={'Content-Type': 'application/json'})
            assert response.status_code == 422, (method, path, body, response.status_code)


def test_production_files_are_private(production):
    sign_in(production.url)
    for path in production.data.rglob('*'):
        assert path.stat().st_mode & 0o077 == 0, path
