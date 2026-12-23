"""Persistent model profiles and secret handling use the actual HTTP API."""
import json
import httpx
import pytest


def profile(**changes):
    return {'engine': 'fixture', 'model': 'fixture-model', 'name': 'Balanced',
            'params': {'temperature': .3, 'max_tokens': 123, 'system': 'Be precise'},
            'tools': ['web_search'], 'default': True, **changes}


def test_profiles_scoped_defaults_update_delete_and_restart(arena):
    first = arena.post('/api/profiles', profile()).json()
    other = arena.post('/api/profiles', profile(model='fixture-vision')).json()
    assert arena.post('/api/profiles', profile(name='balanced')).status_code == 409
    second = arena.post('/api/profiles', profile(name='Creative')).json()
    rows = arena.get('/api/profiles').json()['profiles']
    assert {x['id'] for x in rows if x['default']} == {other['id'], second['id']}
    response = httpx.put(arena.url + '/api/profiles/' + first['id'], json=profile(name='Precise', default=True))
    assert response.status_code == 200
    before = arena.get('/api/profiles').json()
    arena.restart()
    assert arena.get('/api/profiles').json() == before
    assert httpx.delete(arena.url + '/api/profiles/' + first['id']).status_code == 200
    assert httpx.delete(arena.url + '/api/profiles/' + first['id']).status_code == 404
    assert httpx.put(arena.url + '/api/profiles/missing', json=profile()).status_code == 404
    assert arena.get('/api/health').json() == {'status': 'ok'}
    assert 'fixture-secret' not in json.dumps(before)


@pytest.mark.parametrize('changes', [
    {'engine': 'missing'}, {'name': ' '}, {'name': 'x'*81}, {'model': 3},
    {'params': {'temperature': -1}}, {'params': {'api_key': 'secret'}},
    {'tools': ['mcp:unknown']}, {'tools': 'web_search'}, {'default': 'yes'},
])
def test_profile_validation_rejects_invalid_payloads(arena, changes):
    assert arena.post('/api/profiles', profile(**changes)).status_code == 422
    assert arena.get('/api/profiles').json() == {'profiles': []}


def test_mcp_secrets_redacted_preserved_and_explicitly_clearable(arena):
    cfg = arena.get('/api/config').json()
    cfg['mcp_servers'] = [{'id': 'private', 'name': 'Private MCP', 'transport': 'http',
                           'url': 'http://127.0.0.1:1/mcp', 'enabled': False,
                           'headers': {'Authorization': 'Bearer http-secret'},
                           'env': {'TOKEN': 'env-secret'}}]
    httpx.put(arena.url + '/api/config', json=cfg).raise_for_status()
    redacted = arena.get('/api/config').json()
    assert 'http-secret' not in json.dumps(redacted)
    assert 'env-secret' not in json.dumps(redacted)
    httpx.put(arena.url + '/api/config', json=redacted).raise_for_status()
    saved = json.loads((arena.data / 'config.json').read_text())['mcp_servers'][0]
    assert saved['headers']['Authorization'] == 'Bearer http-secret'
    assert saved['env']['TOKEN'] == 'env-secret'
    redacted['mcp_servers'][0].update(clear_headers=True, clear_env=True)
    httpx.put(arena.url + '/api/config', json=redacted).raise_for_status()
    saved = json.loads((arena.data / 'config.json').read_text())['mcp_servers'][0]
    assert saved['headers'] == saved['env'] == {}
    redacted['mcp_servers'][0].pop('clear_headers')
    redacted['mcp_servers'][0].pop('clear_env')
    redacted['mcp_servers'][0]['headers'] = ['invalid']
    assert httpx.put(arena.url + '/api/config', json=redacted).status_code == 422


def test_retired_showcase_is_not_advertised_and_returns_404(arena):
    assert not arena.get('/api/config').json()['showcase_available']
    for path in ['/benchmarks','/benchmarks/qwen38_tq3_3090.json','/benchmarks/generated/coral-cathedral.html']:
        assert arena.get(path).status_code==404
