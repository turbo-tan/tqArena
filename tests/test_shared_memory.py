"""Finished tasks are never lost while the Hindsight server is off. The server here is a small stand-in on this computer."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from conftest import free_port
from test_loom import agent, finish, ok, project_commit, task_room, verb

KEY = 'sekret-of-the-test'


class Hindsight:
    """Takes texts like the real one: a text with a known document id replaces the one before."""
    def __init__(self):
        self.port, self.server, self.taken, self.status = free_port(), None, [], 200

    def on(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self):
                body = json.loads(self.rfile.read(int(self.headers.get('content-length') or 0)) or b'null')
                out, status = {'status': 'healthy'}, 200
                if self.path.endswith('/memories'):
                    status = 422 if 'refuse me' in body['items'][0]['content'] else fake.status
                    if status == 200:
                        fake.taken += body['items']
                elif self.path.endswith('/recall'):
                    out = {'results': [{'text': 'from the server', 'context': ''}]}
                data = json.dumps(out).encode()
                self.send_response(status)
                self.send_header('content-length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_PUT = do_POST = answer
        self.server = ThreadingHTTPServer(('127.0.0.1', self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def off(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


@pytest.fixture
def place(arena, monkeypatch, tmp_path):
    fake = Hindsight()
    commit = project_commit(arena, monkeypatch, 'Shop')
    (tmp_path / 'key').write_text(KEY)
    ok(arena.put('/api/loom/memory', {'provider': 'hindsight', 'url': f'http://127.0.0.1:{fake.port}', 'key_file': str(tmp_path / 'key')}))
    key = agent(arena, 'maple')['key']

    def done(title):
        rid = task_room(arena, owner='maple', title=title, project='Shop')
        began = time.monotonic()
        finish(arena, key, rid, 'Result of ' + title, commit)
        assert time.monotonic() - began < 3  # nobody waits for the memory
        return rid
    yield fake, key, done
    fake.off()


def waits(arena, count):
    """Looking at the page also asks the server whether it is back."""
    end = time.monotonic() + 8
    while (now := ok(arena.get('/api/loom/memory'))['waiting']) != count and time.monotonic() < end:
        time.sleep(.1)
    assert now == count


def test_results_wait_for_the_server_and_go_once_and_in_order(arena, place):
    fake, _, done = place
    ids = [done(title) for title in ('First', 'Second')]
    waits(arena, 2)
    arena.restart()  # they wait on disk
    ids.append(done('Third'))
    waits(arena, 3)
    fake.on()
    waits(arena, 0)
    assert [item['document_id'] for item in fake.taken] == ids
    assert "Task 'First'" in fake.taken[0]['content'] and fake.taken[0]['timestamp'] < fake.taken[1]['timestamp']
    ids.append(done('Fourth'))
    waits(arena, 0)
    arena.restart()
    waits(arena, 0)
    assert [item['document_id'] for item in fake.taken] == ids


def test_a_search_works_while_the_server_is_off_and_names_no_address(arena, place):
    fake, key, done = place
    done('Blue door')
    ok(verb(arena, key, 'remember', content='The blue paint is in the cellar'))
    for found in (ok(verb(arena, key, 'recall', query='blue', scope='both')),
                  ok(httpx.get(arena.url + '/api/loom/memory/search', params={'q': 'blue'}))):
        assert found['provider'] == 'builtin' and "Task 'Blue door'" in found['results'][0]['text']
        assert found['note'].startswith('Hindsight does not answer.') and str(fake.port) not in json.dumps(found)
    assert [r['from'] for r in ok(verb(arena, key, 'recall', query='blue'))['results']] == ['tasks', 'mine']
    log = arena.log_path.read_text()
    assert KEY not in log and str(fake.port) not in log
    fake.on()
    found = ok(verb(arena, key, 'recall', query='blue', scope='tasks'))
    assert found == {'provider': 'hindsight', 'results': [{'text': 'from the server', 'context': '', 'from': 'tasks'}]}


def test_a_wrong_key_waits_and_a_refused_text_does_not_block_the_others(arena, place):
    fake, _, done = place
    fake.status = 401
    fake.on()
    done('refuse me')
    good = done('Good')
    waits(arena, 1)
    fake.status = 200
    waits(arena, 0)
    assert [item['document_id'] for item in fake.taken] == [good]


def test_what_an_older_version_gave_up_is_sent_after_the_update(arena, place):
    from tq_arena.store import DuckDBStore

    fake, _, done = place
    rid = done('Old one')
    arena.stop()
    file = next(arena.data.glob('*.duckdb'))
    store = DuckDBStore(file)
    store._q("DELETE FROM control_records WHERE namespace IN ('loom_memory','loom_memory_wait')")
    store.control_put('loom_memory_log', rid, {'t': 1, 'note': 'failed: All connection attempts failed'})
    store.close()
    fake.on()
    arena.start()
    waits(arena, 0)
    assert [item['document_id'] for item in fake.taken] == [rid]


def test_nothing_is_kept_when_memory_is_off(arena, place):
    fake, key, done = place
    ok(arena.put('/api/loom/memory', {'provider': 'none'}))
    done('Not kept')
    ok(arena.put('/api/loom/memory', {'provider': 'builtin'}))
    assert ok(verb(arena, key, 'recall', query='kept'))['results'] == []


@pytest.mark.e2e
def test_the_page_says_what_waits(page, arena, place):
    from playwright.sync_api import expect

    fake, _, done = place
    done('Blue door')
    page.goto(arena.url + '/loom#memory')
    expect(page.get_by_text('1 result waits for Hindsight.')).to_be_visible()
    page.get_by_role('textbox', name='Search memory').fill('blue')
    page.get_by_role('button', name='Search', exact=True).click()
    expect(page.get_by_text('Hindsight does not answer. This was found')).to_be_visible()
    expect(page.locator('.memory-result')).to_have_count(1)
