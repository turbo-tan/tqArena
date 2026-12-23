"""Buffered provider output must not become a client-clock decode benchmark."""
import httpx
import pytest
from test_backend import chat_events, final


@pytest.mark.parametrize("prompt", ["USAGE_ONLY", "Measured"])
def test_buffered_connection_retains_usage_without_decode_rate(arena, prompt):
    cfg = arena.get('/api/config').json()
    cfg['engines'][0]['metrics_mode'] = 'usage_only'
    assert arena.post('/api/engines/test', cfg['engines'][0]).status_code == 200
    assert httpx.put(arena.url + '/api/config', json=cfg).status_code == 200
    _, events = chat_events(arena, prompt)
    metrics = final(events)['metrics']
    assert metrics['completion_tokens'] == 24
    assert metrics['prompt_tokens'] is not None
    assert metrics.get('decode_tps') is None
    assert metrics.get('prefill_tps') is None
    assert metrics['ttft_ms'] > 0
    assert metrics['source'] == 'usage_only'
    assert not metrics['winner_eligible']


def test_credential_reference_is_masked_and_can_be_cleared(arena, tmp_path):
    path = tmp_path / 'provider-key'; path.write_text('fixture-secret')
    config = arena.get('/api/config').json()
    config['engines'][0]['api_key'] = ''
    config['engines'][0]['api_key_ref'] = {'file':str(path)}
    assert httpx.put(arena.url+'/api/config',json=config).status_code == 200
    safe = arena.get('/api/config').json()
    assert safe['engines'][0]['api_key_configured'] and 'fixture-secret' not in str(safe)
    assert arena.post('/api/engines/test',safe['engines'][0]).status_code == 200
    safe['engines'][0]['clear_api_key'] = True
    assert httpx.put(arena.url+'/api/config',json=safe).status_code == 200
    assert not arena.get('/api/config').json()['engines'][0]['api_key_configured']
