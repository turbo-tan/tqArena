import json
import time

import httpx
import pytest

from tq_arena.vault import CredentialVault

PASSWORD = 'correct horse battery staple'


def test_encryption_migrates_every_credential_and_restart_requires_password(tmp_path):
    path = tmp_path / 'config.json'
    original = {'engines': [{'api_key': 'private-engine-key'}], 'web_search': {'api_key': 'private-search-key'}, 'mcp_servers': [{'env': {'TOKEN': 'private-env-key'}, 'headers': {'Authorization': 'private-header-key'}}]}
    path.write_text(json.dumps(original))
    vault = CredentialVault(path)
    token, csrf = vault.setup('owner', PASSWORD, {})
    assert vault.session(token)['csrf'] == csrf
    assert vault.load({}) == original
    assert not any(secret in path.read_text() for secret in ('private-engine-key', 'private-search-key', 'private-env-key', 'private-header-key', PASSWORD))
    assert path.stat().st_mode & 0o777 == 0o600
    vault = CredentialVault(path)
    with pytest.raises(PermissionError): vault.load({})
    with pytest.raises(ValueError): vault.login('owner', 'wrong password')
    with pytest.raises(ValueError): vault.login('someone else', PASSWORD)
    token, _ = vault.login('owner', PASSWORD)
    assert vault.load({}) == original
    updated = {'engines': [{'api_key': 'replacement-key'}]}
    vault.save(updated); assert 'replacement-key' not in path.read_text()
    vault.lock(); assert vault.session(token) is None
    with pytest.raises(PermissionError): vault.load({})
    vault.login('owner', PASSWORD); assert vault.load({}) == updated


def test_tamper_expiry_and_setup_cannot_replace_owner(tmp_path):
    path = tmp_path / 'vault.json'; vault = CredentialVault(path)
    token, _ = vault.setup('owner', PASSWORD, {'token': 'secret'})
    with pytest.raises(ValueError): vault.setup('other', PASSWORD, {})
    for session in vault._sessions.values(): session['expires'] = time.monotonic() - 1
    assert vault.session(token) is None and not vault.unlocked
    envelope = json.loads(path.read_text()); envelope['ciphertext'] = envelope['ciphertext'][:-10] + 'tamperedxx'
    path.write_text(json.dumps(envelope))
    with pytest.raises(ValueError): vault.login('owner', PASSWORD)


def test_login_lock_csrf_and_masked_save_work_over_http(arena):
    with httpx.Client(base_url=arena.url) as client:
        response = client.post('/api/auth/setup', json={'username': 'owner', 'password': PASSWORD})
        assert response.status_code == 200
        assert 'HttpOnly' in response.headers['set-cookie'] and 'SameSite=strict' in response.headers['set-cookie']
        csrf = response.json()['csrf']; headers = {'X-Arena-CSRF': csrf}
        assert client.get('/api/auth/status').json()['authenticated']
        config = client.get('/api/config').json()
        assert config['engines'][0]['api_key_configured'] and 'fixture-secret' not in json.dumps(config)
        assert httpx.get(arena.url + '/api/config').status_code == 401
        assert httpx.get(arena.url + '/api/sessions').status_code == 401
        assert client.put('/api/config', json=config).status_code == 403
        assert client.put('/api/config', json=config, headers={**headers, 'Origin': 'https://attacker.invalid'}).status_code == 403
        config['engines'][0]['api_key'] = ''
        assert client.put('/api/config', json=config, headers=headers).status_code == 200
        assert 'fixture-secret' not in (arena.data / 'config.json').read_text()
        config['engines'][0]['api_key'] = 'new-encrypted-key'
        assert client.put('/api/config', json=config, headers=headers).status_code == 200
        assert 'new-encrypted-key' not in (arena.data / 'config.json').read_text()
        arena.restart()
        assert client.get('/api/config').status_code == 401
        response = client.post('/api/auth/login', json={'username': 'owner', 'password': PASSWORD})
        assert response.status_code == 200
        headers = {'X-Arena-CSRF': response.json()['csrf']}
        assert client.get('/api/config').json()['engines'][0]['api_key_configured']
        assert client.post('/api/auth/lock', headers=headers).status_code == 200
        assert client.get('/api/config').status_code == 401
        assert not client.get('/api/auth/status').json()['authenticated']
        for _ in range(5): assert client.post('/api/auth/login', json={'username':'owner','password':'incorrect'}).status_code == 401
        assert client.post('/api/auth/login', json={'username':'owner','password':'incorrect'}).status_code == 429


def test_plaintext_secret_save_is_blocked_outside_fixture_mode(tmp_path, monkeypatch):
    from tq_arena import server
    monkeypatch.setattr(server, 'TEST_MODE', False)
    monkeypatch.setattr(server, 'vault', CredentialVault(tmp_path/'config.json'))
    config = {'engines': [{'id':'test','name':'test','base_url':'https://example.com/v1','api_key':'secret'}]}
    with pytest.raises(ValueError, match='Credential vault'): server.save_config(config)
    assert not (tmp_path/'config.json').exists()


def test_room_socket_requires_login_and_same_origin(arena):
    from websockets.sync.client import connect
    from websockets.exceptions import InvalidStatus
    with httpx.Client(base_url=arena.url) as client:
        response = client.post('/api/auth/setup', json={'username': 'owner', 'password': PASSWORD})
        assert response.status_code == 200
        headers = {'X-Arena-CSRF': response.json()['csrf']}
        room = client.post('/api/rooms', json={}, headers=headers).json()
        url = arena.url.replace('http:', 'ws:') + '/api/rooms/' + room['id'] + '/ws'
        with pytest.raises(InvalidStatus):
            with connect(url): pass
        cookie = 'arena_session=' + client.cookies['arena_session']
        with pytest.raises(InvalidStatus):
            with connect(url, origin='https://attacker.invalid', additional_headers={'Cookie': cookie}): pass
        with connect(url, origin=arena.url, additional_headers={'Cookie': cookie}) as ws:
            assert json.loads(ws.recv())['type'] == 'snapshot'
        assert client.post('/api/auth/lock', headers=headers).status_code == 200
        assert client.get('/api/rooms').status_code == 401


def test_lock_revokes_open_room_socket(arena):
    from websockets.sync.client import connect
    from websockets.exceptions import ConnectionClosed
    with httpx.Client(base_url=arena.url) as client:
        response = client.post('/api/auth/setup', json={'username':'owner','password':PASSWORD})
        headers = {'X-Arena-CSRF':response.json()['csrf']}
        rid = client.post('/api/rooms',json={},headers=headers).json()['id']
        cookie = 'arena_session=' + client.cookies['arena_session']
        with connect(arena.url.replace('http:', 'ws:') + '/api/rooms/' + rid + '/ws',origin=arena.url,additional_headers={'Cookie':cookie}) as ws:
            assert json.loads(ws.recv())['type'] == 'snapshot'
            assert client.post('/api/auth/lock',headers=headers).status_code == 200
            with pytest.raises(ConnectionClosed): ws.recv(timeout=4)
