"""`tq-arena doctor` finds what is broken, says how to repair it, and changes nothing."""
import json
import os
import subprocess
import sys

from tq_arena.listen import setup
from test_loom import agent, ok


def doctor(arena, home, *more):
    env = {'HOME': str(home), 'PATH': '/usr/bin:/bin', 'TQ_ARENA_DATA_DIR': str(home / 'data')}
    done = subprocess.run([sys.executable, '-m', 'tq_arena.server', 'doctor', '--url', arena.url, *more],
                          env={**env, 'PYTHONPATH': os.getcwd()}, capture_output=True, text=True, timeout=60)
    assert 'Traceback' not in done.stderr, done.stderr
    return done.returncode, done.stdout


def test_a_connected_agent_is_fine_and_its_messages_stay_unread(arena, tmp_path):
    key = agent(arena, 'patient')['key']
    path = setup('codex', arena.url, key, 'patient', home=tmp_path)
    room = arena.post('/api/loom/chats/patient', {}).json()['room']
    arena.post(f'/api/rooms/{room}/comment', {'content': 'Hello'})
    before = path.read_text()
    _, said = doctor(arena, tmp_path)
    assert f'tqArena answers at {arena.url}' in said and 'Codex as @patient hears tqArena' in said
    assert key not in said and path.read_text() == before
    assert ok(arena.get(f'/api/loom/presence/{room}'))['agents'][0]['state'] == 'waiting'


def test_problems_come_with_a_repair(arena, tmp_path):
    setup('claude_code', arena.url, 'a-wrong-key', 'stranger', home=tmp_path)
    (tmp_path / '.config/tqarena/listen.py').write_text('old')
    (tmp_path / '.codex').mkdir()
    (tmp_path / '.codex/hooks.json').write_text('{broken')
    (tmp_path / 'backups').mkdir()
    code, said = doctor(arena, tmp_path, '--backups', str(tmp_path / 'backups'))
    assert code == 1
    for part in ('@stranger: the board refuses its key (401)', 'New connect line', 'settings file of Codex is damaged',
                 'listener of your agents is from another version', 'No backup in'):
        assert part in said, said


def test_setup_again_updates_the_listener(tmp_path):
    copy = tmp_path / '.config/tqarena/listen.py'
    setup('codex', 'http://127.0.0.1:1', 'k', 'patient', home=tmp_path)
    fresh = copy.read_bytes()
    copy.write_text('old')
    subprocess.run([sys.executable, '-m', 'tq_arena.server', 'setup', '--guided', '--no-open', '--port', '1'], timeout=60, capture_output=True, check=True,
                   env={'HOME': str(tmp_path), 'PATH': '/usr/bin:/bin', 'TQ_ARENA_DATA_DIR': str(tmp_path / 'data'), 'PYTHONPATH': os.getcwd()})
    assert copy.read_bytes() == fresh
    assert len(json.loads((tmp_path / '.codex/hooks.json').read_text())['hooks']) == 3
