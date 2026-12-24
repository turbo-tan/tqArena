"""Does an agent hear a message: listening, received, answering, answered. And the setup that makes it hear."""
import json
import subprocess
import sys
import threading
import time
import urllib.request

import pytest

from tq_arena.listen import setup
from test_loom import agent, ok


def say(arena, key, verb, body):
    request = urllib.request.Request(f'{arena.url}/agent/v1/{verb}', json.dumps(body).encode(),
                                     {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    return json.load(urllib.request.urlopen(request, timeout=10))


def wait_call(arena, key, seconds, after=0):
    request = urllib.request.Request(f'{arena.url}/agent/v1/wait?since_id={after}&timeout={seconds}', headers={'Authorization': 'Bearer ' + key})
    return json.load(urllib.request.urlopen(request, timeout=seconds + 5))


def test_the_states_of_one_message(arena):
    key = agent(arena, 'hearer')['key']
    room = arena.post('/api/loom/chats/hearer', {}).json()['room']

    def state():
        return ok(arena.get(f'/api/loom/presence/{room}'))['agents']
    assert state() == []
    assert arena.post(f'/api/rooms/{room}/comment', {'content': 'Are you there?'}).status_code == 201
    first = state()[0]
    assert (first['agent'], first['state'], first['listening']) == ('hearer', 'waiting', False)
    assert len(wait_call(arena, key, 5)['events']) == 1
    assert (state()[0]['state'], state()[0]['listening']) == ('answering', True)
    say(arena, key, 'send_message', {'body': 'I hear you'})
    now = ok(arena.get(f'/api/loom/presence/{room}'))
    assert now['agents'][0]['state'] == 'answered' and now['last_seq'] == 2


def test_an_open_wait_call_is_listening(arena):
    key = agent(arena, 'waiter')['key']

    def listening():
        return {a['agent']: a['listening'] for a in ok(arena.get('/api/loom/presence'))['agents']}['waiter']
    assert listening() is False
    call = threading.Thread(target=wait_call, args=(arena, key, 3))
    call.start()
    time.sleep(1)
    assert listening() is True
    call.join()


@pytest.mark.parametrize('app, file', [('claude_code', '.claude/settings.json'), ('codex', '.codex/hooks.json')])
def test_setup_keeps_what_is_there_and_can_run_again(tmp_path, app, file):
    path = tmp_path / file
    path.parent.mkdir(parents=True)
    mine = {'model': 'x', 'hooks': {'Stop': [{'hooks': [{'type': 'command', 'command': 'my-own'}]}]}}
    path.write_text(json.dumps(mine))
    path.chmod(0o600)
    for url in ('http://old', 'http://new'):
        assert setup(app, url, 'secret-key', 'helper', home=tmp_path) == path
    now = json.loads(path.read_text())
    assert now['model'] == 'x' and now['hooks']['Stop'][0] == mine['hooks']['Stop'][0]
    assert [len(now['hooks'][e]) for e in ('SessionStart', 'UserPromptSubmit', 'Stop')] == [1, 1, 2]
    command = now['hooks']['Stop'][1]['hooks'][0]['command']
    assert 'http://new' in command and 'secret-key' not in path.read_text()
    assert path.with_name(path.name + '.before-tqarena').stat().st_mode & 0o77 == 0
    key = tmp_path / '.config/tqarena/helper.key'
    assert key.read_text().strip() == 'secret-key' and key.stat().st_mode & 0o77 == 0


def test_setup_for_antigravity_and_a_broken_file(tmp_path):
    path = setup('antigravity', 'http://a', 'k', 'neo', home=tmp_path)
    assert list(json.loads(path.read_text())) == ['tqarena-neo']
    path.write_text('{broken')
    with pytest.raises(ValueError):
        setup('antigravity', 'http://a', 'k', 'neo', home=tmp_path)
    assert path.read_text() == '{broken'


def test_the_connect_line_brings_a_listener_that_runs_alone(arena, tmp_path):
    made = agent(arena, 'far-away')
    line = made['connect']['claude_code']
    assert '--setup claude_code --name far-away' in line
    program = tmp_path / 'listen.py'
    program.write_bytes(urllib.request.urlopen(arena.url + '/agent/listen.py', timeout=5).read())
    done = subprocess.run([sys.executable, '-I', program, '--url', arena.url, '--setup', 'codex', '--name', 'far-away'],
                          env={'HOME': str(tmp_path), 'LOOM_KEY': made['key']}, capture_output=True, text=True, timeout=20)
    assert done.returncode == 0 and made['key'] not in done.stdout, done.stderr
    hook = json.loads((tmp_path / '.codex/hooks.json').read_text())['hooks']['Stop'][0]['hooks'][0]['command']
    room = arena.post('/api/loom/chats/far-away', {}).json()['room']
    assert arena.post(f'/api/rooms/{room}/comment', {'content': 'Good morning'}).status_code == 201
    said = subprocess.run(hook, shell=True, input='{"hook_event_name": "SessionStart"}', capture_output=True, text=True,
                          env={'HOME': str(tmp_path), 'PATH': '/usr/bin:/bin'}, timeout=20).stdout
    assert 'Good morning' in said
