"""A task that was sent back is worked on once: what the agent has dealt with never starts it again."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class Worker(BaseHTTPRequestHandler):
    """A model that hands in its task in one step, whenever it is woken up."""
    def log_message(self, *a):
        pass

    def answer(self, kind, data):
        self.send_response(200)
        self.send_header('content-type', kind)
        self.send_header('content-length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.answer('application/json', b'{"data": [{"id": "m"}]}')

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['content-length'])))
        delta, reason = {'content': 'done'}, 'stop'
        if not any(m['role'] == 'tool' for m in body['messages']):  # the start of a run
            brief = json.loads(body['messages'][1]['content'])
            self.server.runs.append(brief['inbox'])
            self.server.started.set()
            self.server.go_on.wait(10)
            task = {'task_id': brief['inbox'][-1]['task_id']}
            calls = [('update_task', task | {'plan': 'Write it', 'status': 'planned'}), ('update_task', task | {'status': 'building'}),
                     ('add_task_comment', task | {'body': f'Version {len(self.server.runs)}'}), ('update_task', task | {'results': 'The page'}),
                     ('report_gate', task | {'passed': True, 'summary': 'Read it'}), ('send_task_for_review', task)]
            delta, reason = {'tool_calls': [{'index': i, 'id': f'c{i}', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(value)}}
                                            for i, (name, value) in enumerate(calls)]}, 'tool_calls'
        chunks = [{'choices': [{'index': 0, 'delta': delta, 'finish_reason': reason}]}, {'usage': {'prompt_tokens': 9, 'completion_tokens': 9}, 'choices': []}]
        self.answer('text/event-stream', (''.join('data: ' + json.dumps(c) + '\n\n' for c in chunks) + 'data: [DONE]\n\n').encode())


@pytest.fixture
def worker():
    server = ThreadingHTTPServer(('127.0.0.1', 0), Worker)
    server.runs, server.started, server.go_on = [], threading.Event(), threading.Event()
    server.go_on.set()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.go_on.set()
    server.shutdown()


def settled(arena, rid):
    """The task when its agent has stopped, and is still stopped a moment later."""
    quiet, deadline = 0, time.monotonic() + 20
    while quiet < 8:
        assert time.monotonic() < deadline, 'the agent never stops'
        card = arena.get(f'/api/rooms/{rid}/task').json()
        quiet = quiet + 1 if card['worker'] and not card['worker']['active'] and card['worker']['note'] == 'idle' else 0
        time.sleep(.1)
    return card


@pytest.fixture
def delivered(arena, worker):
    """A task whose first version waits for the owner."""
    config = arena.get('/api/config').json()
    config['engines'].append({'id': 'local', 'name': 'Local', 'kind': 'openai', 'base_url': f'http://127.0.0.1:{worker.server_port}/v1', 'model': 'm', 'api_key': ''})
    assert arena.put('/api/config', config).status_code == 200
    profile = arena.post('/api/profiles', {'engine': 'local', 'model': 'm', 'name': 'Helper', 'params': {}}).json()
    assert arena.post('/api/loom/agents', {'name': 'helper', 'profile_id': profile['id']}).status_code == 201
    rid = arena.post('/api/rooms', {}).json()['id']
    assert arena.put(f'/api/rooms/{rid}/task', {'title': 'A page', 'goal': 'Write a page', 'owner': 'helper'}).status_code == 200
    assert settled(arena, rid)['state'] == 'review' and len(worker.runs) == 1
    worker.started.clear()
    return rid


def comments(arena, rid):
    return [m['content'] for m in arena.get(f'/api/rooms/{rid}').json()['messages'] if m['kind'] in ('human', 'agent')]


def test_a_note_and_a_move_in_two_requests_are_one_job(arena, worker, delivered):
    """The move arrives when the agent has already started because of the note."""
    worker.go_on.clear()
    assert arena.post(f'/api/rooms/{delivered}/comment', {'content': 'Sent back: a bigger title'}).status_code == 201
    assert worker.started.wait(5)
    assert arena.put(f'/api/rooms/{delivered}/task', {'state': 'building'}).status_code == 200
    worker.go_on.set()
    card = settled(arena, delivered)
    assert card['state'] == 'review', [h['note'] for h in card['history']]
    assert len(worker.runs) == 2, worker.runs[2:]
    assert comments(arena, delivered) == ['Version 1', 'Sent back: a bigger title', 'Version 2']


@pytest.mark.parametrize('change', ['a note', 'a new goal'])
def test_what_is_said_during_the_work_is_still_heard(arena, worker, delivered, change):
    worker.go_on.clear()
    arena.put(f'/api/rooms/{delivered}/task', {'state': 'building'})
    assert worker.started.wait(5)
    if change == 'a note':
        arena.post(f'/api/rooms/{delivered}/comment', {'content': 'And a picture'})
    else:
        arena.put(f'/api/rooms/{delivered}/task', {'goal': 'Write a page with a picture'})
    worker.go_on.set()
    assert settled(arena, delivered)['state'] == 'review'
    assert len(worker.runs) == 3


def test_send_back_is_one_request(arena, worker, delivered):
    sent = arena.put(f'/api/rooms/{delivered}/task', {'state': 'building', 'note': 'Sent back: a bigger title'})
    assert sent.status_code == 200 and sent.json()['state'] == 'building'
    assert settled(arena, delivered)['state'] == 'review'
    assert [[event['type'] for event in run] for run in worker.runs[1:]] == [['task', 'mention']]
    assert comments(arena, delivered) == ['Version 1', 'Sent back: a bigger title', 'Version 2']


def test_a_refused_move_leaves_no_note(arena, worker, delivered):
    url = f'/api/rooms/{delivered}/task'
    assert arena.put(url, {'state': 'planned', 'note': 'Sent back: no'}).status_code == 409
    assert arena.put(url, {'state': 'building', 'note': 5}).status_code == 422
    assert comments(arena, delivered) == ['Version 1'] and arena.get(url).json()['state'] == 'review'


@pytest.mark.e2e
def test_the_send_back_button(arena, worker, delivered, browser):
    page = browser.new_page()
    page.goto(f'{arena.url}/loom?task={delivered}')
    page.get_by_role('button', name='Send back', exact=True).click()
    page.get_by_role('dialog').get_by_label('What should change').fill('a bigger title')
    page.get_by_role('dialog').get_by_role('button', name='Send back', exact=True).click()
    page.get_by_text('Version 2', exact=True).wait_for(timeout=10000)
    page.get_by_text('Sent back: a bigger title').wait_for(timeout=5000)
    assert settled(arena, delivered)['state'] == 'review' and len(worker.runs) == 2
    page.close()
