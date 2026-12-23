"""Bridge authorization and disconnect cleanup over actual HTTP/subprocesses."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import httpx
import pytest

from conftest import ROOT, free_port
from tq_arena.credentials import resolve
from tq_arena.provider_bridge import read_config


@pytest.fixture
def bridge(tmp_path, engine):
    token = 'bridge-test-' + 't' * 32
    auth = tmp_path / 'auth'; auth.write_text(token); auth.chmod(0o600)
    config = {'auth': {'file': str(auth)}, 'providers': {'test': {'kind': 'openai', 'models': ['fixture-model'], 'base_url': engine.url, 'api_key_ref': {'env': 'BRIDGE_FIXTURE_KEY'}}}, 'timeout_seconds': 10}
    processes = []
    def start(overrides=None):
        path = tmp_path / ('config-' + str(len(processes)) + '.json')
        path.write_text(json.dumps(config | (overrides or {})))
        port = free_port(); url = f'http://127.0.0.1:{port}'
        log = (tmp_path / ('bridge-' + str(port) + '.log')).open('wb')
        env = dict(os.environ, BRIDGE_FIXTURE_KEY='fixture-secret', PYTHONPATH=str(ROOT))
        process = subprocess.Popen([os.environ.get('ARENA_TEST_PYTHON', sys.executable), '-m', 'tq_arena.provider_bridge', '--config', str(path), '--port', str(port)], cwd=ROOT, env=env, stdout=log, stderr=log)
        processes.append((process, log))
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                if httpx.get(url + '/health', timeout=.2).status_code == 200:
                    return url, {'Authorization': 'Bearer ' + token}
            except httpx.HTTPError:
                pass
            time.sleep(.05)
        raise RuntimeError('Bridge did not start')
    yield start
    for process, log in processes:
        process.terminate()
        try: process.wait(timeout=5)
        except subprocess.TimeoutExpired: process.kill(); process.wait(timeout=3)
        log.close()


def test_authenticated_bridge_round_trip_and_validation(bridge, engine):
    url, headers = bridge()
    assert httpx.get(url + '/test/v1/models').status_code == 401
    assert httpx.get(url + '/test/v1/models', headers=headers).json()['data'][0]['id'] == 'fixture-model'
    body = {'model': 'fixture-model', 'stream': True, 'messages': [{'role': 'user', 'content': 'USAGE_ONLY'}], 'max_tokens': 64}
    response = httpx.post(url + '/test/v1/chat/completions', json=body, headers=headers)
    assert response.status_code == 200 and '[DONE]' in response.text
    assert engine.requests[-1]['authorization'] == 'Bearer fixture-secret'
    for change in ({'model': 'wrong'}, {'messages': [1]}, {'max_tokens': True}, {'tools': [1]}):
        assert httpx.post(url + '/test/v1/chat/completions', json=body | change, headers=headers).status_code == 422
    assert httpx.post(url + '/test/v1/chat/completions', content=b'{bad', headers=headers).status_code == 422
    assert httpx.post(url + '/test/v1/chat/completions', content=b'x' * 1048577, headers=headers).status_code == 413


def test_cli_disconnect_terminates_child(bridge, tmp_path):
    pidfile = tmp_path / 'child.pid'
    executable = tmp_path / 'fake-claude'
    executable.write_text('#!/usr/bin/env python3\nimport json,time,os\nfrom pathlib import Path\nPath(' + repr(str(pidfile)) + ').write_text(str(os.getpid()))\nprint(json.dumps({"type":"stream_event","event":{"type":"content_block_delta","delta":{"type":"text_delta","text":"partial"}}}),flush=True)\ntime.sleep(60)\n')
    executable.chmod(0o700)
    url, headers = bridge({'providers': {'claude': {'kind': 'claude-cli', 'models': ['test-model'], 'executable': str(executable)}}})
    with httpx.stream('POST', url + '/claude/v1/chat/completions', json={'model':'test-model','stream':True,'messages':[{'role':'user','content':'hello'}]}, headers=headers, timeout=10) as response:
        for line in response.iter_lines():
            if 'partial' in line: break
    pid = int(pidfile.read_text()); deadline = time.monotonic() + 7
    while time.monotonic() < deadline:
        try: os.kill(pid, 0)
        except ProcessLookupError: break
        time.sleep(.05)
    else:
        os.kill(pid, 9)
        pytest.fail('CLI child survived client disconnect')


def test_secret_reference_errors_do_not_expose_values(tmp_path):
    path = tmp_path / 'secret.json'; path.write_text(json.dumps({'key':'private-fixture-token'}))
    assert resolve({'file':str(path),'path':['key']}) == 'private-fixture-token'
    with pytest.raises(ValueError, match='unavailable'):
        resolve({'file':str(path),'path':['missing']})
    path = tmp_path / 'bad-config.json'
    path.write_text(json.dumps({'auth':{'env':'TOKEN'},'providers':{'test':{'kind':'openai','models':['x'],'base_url':'http://external.invalid'}}}))
    with pytest.raises(ValueError, match='HTTPS'):
        read_config(path)
