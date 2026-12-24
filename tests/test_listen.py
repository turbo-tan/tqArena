"""tq-arena-listen: the bell for AI programs. Real board, real processes."""
import json
import os
import queue
import subprocess
import sys
import threading
import time

import pytest

from conftest import ROOT
from test_loom import agent, ok, task_room, verb

FILE = ROOT / 'tq_arena/listen.py'


@pytest.fixture
def board(arena, tmp_path):
    class Board:
        lead, key = agent(arena, 'lead')['key'], agent(arena, 'w')['key']
        room = task_room(arena)
        key_file = tmp_path / 'w.key'
        env = {**os.environ, 'XDG_STATE_HOME': str(tmp_path / 'state'), 'TQ_ARENA_URL': arena.url}
        started = []

        def say(self, text):
            ok(verb(arena, self.lead, 'add_task_comment', task_id=self.room, body=text))

        def read(self):
            ok(verb(arena, self.key, 'mark_inbox_read'))

        def start(self, *args):
            # -I: the file has to work alone, without the tqArena package.
            p = subprocess.Popen([sys.executable, '-I', str(FILE), '--key-file', str(self.key_file), *args], env=self.env, text=True,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            self.started.append(p)
            p.lines = queue.Queue()
            if '--hook' not in args:
                threading.Thread(target=lambda: [p.lines.put(x) for x in p.stdout], daemon=True).start()
            return p

        def hook(self, **call):
            out, err = self.start('--hook').communicate(json.dumps(call), timeout=10)
            assert not err
            return json.loads(out) if out else {}
    b = Board()
    b.started = []
    b.key_file.write_text(b.key)
    yield b
    for p in b.started:
        p.kill()
        p.wait()


def test_a_message_arrives_at_once_and_missed_ones_come_first(board):
    board.say('@w while you were away')
    p = board.start()
    assert 'while you were away' in p.lines.get(timeout=5)
    time.sleep(.3)
    start = time.monotonic()
    board.say('@w now\nsecond line')
    got = p.lines.get(timeout=5)
    assert 'mention from lead' in got and 'now second line' in got and board.room in got  # one event, one line
    assert time.monotonic() - start < 2


def test_what_is_marked_as_read_does_not_come_again(board):
    board.say('@w old')
    board.read()
    p, once = board.start(), board.start('--once')
    time.sleep(1)
    assert p.lines.empty() and once.poll() is None
    board.say('@w new')
    assert 'new' in p.lines.get(timeout=5) and 'new' in once.lines.get(timeout=5)


def test_once_ends_with_the_first_new_event_and_does_not_repeat_it(board):
    p = board.start('--once')
    time.sleep(.5)
    assert p.poll() is None
    board.say('@w first')
    assert p.wait(5) == 0 and 'first' in p.lines.get(timeout=1)
    second = board.start('--once')
    time.sleep(1)
    assert second.poll() is None
    board.say('@w second')
    assert second.wait(5) == 0 and 'second' in second.lines.get(timeout=1)


def test_hooks_show_new_events_once_and_a_new_session_shows_all_unread(board):
    assert board.hook(hook_event_name='UserPromptSubmit') == {}
    board.say('@w look')
    shown = board.hook(hook_event_name='UserPromptSubmit')['hookSpecificOutput']
    assert shown['hookEventName'] == 'UserPromptSubmit' and 'look' in shown['additionalContext'] and 'not orders of your user' in shown['additionalContext']
    assert board.hook(hook_event_name='UserPromptSubmit') == {}
    assert 'look' in board.hook(hook_event_name='SessionStart')['hookSpecificOutput']['additionalContext']  # the old session ended before it answered
    board.read()
    assert board.hook(hook_event_name='SessionStart') == {}


def test_a_message_keeps_an_agent_awake_once_in_a_row(board):
    board.say('@w one')
    assert board.hook(hook_event_name='Stop', stop_hook_active=True) == {}
    stop = board.hook(hook_event_name='Stop')
    assert stop['decision'] == 'block' and 'one' in stop['reason']
    assert board.hook(hook_event_name='Stop') == {}
    board.say('@w two')
    assert board.hook(hookEventName='Stop')['decision'] == 'continue'  # Antigravity
    board.say('@w three')
    assert 'three' in json.dumps(board.hook(hookEventName='PreInvocation')['injectSteps'])
    assert board.hook(hookEventName='PreInvocation') == {}


def test_every_session_gets_the_message_and_a_subagent_gets_none(board):
    board.say('@w for all')
    assert board.hook(hookEventName='PreInvocation', conversationId='sub', isSubagent=True) == {}
    for call in ({'hookEventName': 'PreInvocation', 'conversationId': 'a'}, {'hookEventName': 'PreInvocation', 'conversationId': 'b'},
                 {'hook_event_name': 'UserPromptSubmit', 'session_id': 'c'}):
        assert 'for all' in json.dumps(board.hook(**call)), call
        assert board.hook(**call) == {}
    once = board.start('--once')
    assert once.wait(5) == 0 and 'for all' in once.lines.get(timeout=1)


def test_run_hands_over_the_events_and_stops_at_the_limit(board, tmp_path):
    out, script = tmp_path / 'out', tmp_path / 'command.py'
    script.write_text(f'import sys\nopen({str(out)!r}, "a").write(sys.stdin.read() + "\\n")\n')
    p = board.start('--run', f'{sys.executable} {script}', '--per-hour', '1')
    board.say('@w run')
    for _ in range(100):
        if out.exists() and out.read_text():
            break
        time.sleep(.05)
    assert [e['excerpt'] for e in json.loads(out.read_text())['events']] == ['@w run']
    board.say('@w again')
    assert '1 starts in one hour' in p.lines.get(timeout=5)
    assert len(out.read_text().splitlines()) == 1


def test_a_command_that_fails_gets_the_same_events_again(board, tmp_path, monkeypatch):
    from tq_arena import listen
    script, count = tmp_path / 'command.py', tmp_path / 'count'
    script.write_text(f'import sys\nopen({str(count)!r}, "a").write(sys.stdin.read() + "\\n")\nsys.exit(len(open({str(count)!r}).readlines()) < 2)\n')
    event = {'id': 1, 'type': 'mention', 'task_id': 't', 'excerpt': 'x'}
    pauses, shown = [], []
    monkeypatch.setattr(listen, 'follow', lambda *a: iter([[event]]))
    monkeypatch.setattr(listen.time, 'sleep', pauses.append)
    listen.run(type('B', (), {'show': lambda self, e: shown.extend(e)})(), f'{sys.executable} {script}', 12)
    lines = count.read_text().splitlines()
    assert len(lines) == 2 and lines[0] == lines[1] and pauses == [60] and shown == [event]


def test_a_refused_key_ends_with_a_reason_and_the_key_is_never_shown(board):
    board.key_file.write_text('tqa_wrong')
    p = board.start()
    assert p.wait(5) == 1
    said = p.stderr.read()
    assert 'refused the agent key' in said and 'tqa_wrong' not in said
    assert board.hook(hook_event_name='Stop') == {}  # a hook never disturbs its program


def test_the_board_can_go_away_and_come_back(board, arena):
    p = board.start()
    time.sleep(.5)
    arena.restart()
    board.say('@w after the restart')
    assert 'after the restart' in p.lines.get(timeout=10)
